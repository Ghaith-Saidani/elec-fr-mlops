"""From the current checks and the existing issues to a list of actions. No network here.

The rules:
- One issue per key. The key is a hidden comment on the first line of the issue, not the title.
- A problem opens an issue once. While it stays open, nothing more is written.
- An issue is closed only after two good checks at least 20 hours apart, so a problem that comes
  and goes every day keeps one open issue.
- A problem that returns within 7 days opens its old issue again instead of a new one.
- A person who closes an issue while the problem remains gets 7 quiet days. After that, or if the
  problem went away and came back, the issue is opened again.
- `unknown` changes nothing.
"""

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from elec_mlops.checks import OK, PROBLEM, UNKNOWN, Check

CALM = timedelta(hours=20)  # less than a day, because the start time of the job moves
QUIET = timedelta(days=7)
TEST = "test"
SETTLED = "settled"
HEADER = re.compile(r"<!-- elec-mlops-alert key=([a-z-]+)(?: mark=([\w:-]+))? -->")
TIME = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class Issue:
    """An issue made by the workflow. `closed_at` is None while it is open."""

    number: int
    body: str
    closed_at: datetime | None = None
    closed_by_us: bool = False

    @property
    def key(self) -> str | None:
        return read_header(self.body)[0]

    @property
    def mark(self) -> str | None:
        """Time of the first good check, or `settled` if the problem of a closed issue ended."""
        return read_header(self.body)[1]


@dataclass(frozen=True)
class Action:
    kind: str  # open, reopen, close, or mark: a silent change of the hidden line
    key: str
    number: int | None = None
    title: str = ""
    body: str = ""
    comment: str = ""


def test_check(injected: bool) -> Check:
    """A problem that means nothing, to show the whole cycle. Every normal run ends it."""
    title = "TEST: nothing is broken"
    if injected:
        return Check(TEST, PROBLEM, title, "this problem was injected by hand to test the alerts")
    return Check(TEST, OK, title, "no test problem is injected")


test_check.__test__ = False  # pytest would take it for a test


def plan(checks: list[Check], issues: list[Issue], now: datetime) -> list[Action]:
    actions = []
    for check in checks:
        mine = [issue for issue in issues if issue.key == check.key]
        opened = sorted((i for i in mine if i.closed_at is None), key=lambda issue: issue.number)
        closed = max(
            (i for i in mine if i.closed_at), key=lambda issue: issue.closed_at, default=None
        )
        if check.state == PROBLEM:
            actions += on_problem(check, opened, closed, now)
        elif check.state == OK:
            actions += on_ok(check, opened, closed, now)
        elif check.state != UNKNOWN:
            raise ValueError(f"Unknown state {check.state!r}")
    return actions


def on_problem(
    check: Check, opened: list[Issue], closed: Issue | None, now: datetime
) -> list[Action]:
    if opened:
        return [remark(issue, None) for issue in opened if issue.mark]
    recent = closed is not None and now - closed.closed_at < QUIET
    by_hand = closed is not None and not closed.closed_by_us and closed.mark != SETTLED
    if by_hand and recent:
        # One good check was not enough to call it solved: count again from zero.
        return [remark(closed, None)] if closed.mark else []
    if by_hand or recent:
        comment = f"The problem is here again, or still here: {plain(check.reason)}"
        body = with_mark(closed.body, None)
        return [Action("reopen", check.key, closed.number, body=body, comment=comment)]
    return [Action("open", check.key, title=f"[Alert] {check.title}", body=new_body(check, now))]


def on_ok(check: Check, opened: list[Issue], closed: Issue | None, now: datetime) -> list[Action]:
    actions = []
    comment = f"Solved: {plain(check.reason)}"
    for issue in opened:
        if check.key == TEST or calm(issue, now):
            body = with_mark(issue.body, None)
            actions.append(Action("close", check.key, issue.number, body=body, comment=comment))
        elif issue.mark in (None, SETTLED):
            actions.append(remark(issue, f"{now:{TIME}}"))
    if not opened and closed and not closed.closed_by_us and closed.mark != SETTLED:
        if check.key == TEST or calm(closed, now):
            actions.append(remark(closed, SETTLED))
        elif not closed.mark:
            actions.append(remark(closed, f"{now:{TIME}}"))
    return actions


def calm(issue: Issue, now: datetime) -> bool:
    """Was a check already good long enough ago?"""
    if issue.mark in (None, SETTLED):
        return False
    return now - datetime.strptime(issue.mark, TIME).replace(tzinfo=UTC) >= CALM


def remark(issue: Issue, mark: str | None) -> Action:
    return Action("mark", issue.key, issue.number, body=with_mark(issue.body, mark))


def new_body(check: Check, now: datetime) -> str:
    return (
        f"{header(check.key, None)}\n"
        f"**{plain(check.title)}**\n\n"
        f"Seen on {now:%Y-%m-%d at %H:%M} UTC: {plain(check.reason)}\n\n"
        "This issue is closed automatically when the problem is over. If it is closed by hand "
        "while the problem remains, it stays quiet for 7 days."
    )


def header(key: str, mark: str | None) -> str:
    return f"<!-- elec-mlops-alert key={key}{f' mark={mark}' if mark else ''} -->"


def read_header(body: str) -> tuple[str | None, str | None]:
    """Key and mark. Only the first line counts, and it must hold nothing else."""
    found = HEADER.fullmatch((body or "").split("\n", 1)[0].rstrip("\r"))
    return (found[1], found[2]) if found else (None, None)


def with_mark(body: str, mark: str | None) -> str:
    first, _, rest = body.partition("\n")
    return f"{header(read_header(first)[0], mark)}\n{rest}"


def plain(text: str) -> str:
    """No HTML, no hidden comment, and no notification to a person called @something."""
    return html.escape(text, quote=False).replace("@", "&#64;")
