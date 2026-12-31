from datetime import UTC, datetime, timedelta

import pytest

from elec_mlops import alerts
from elec_mlops.alerts import Issue, plan
from elec_mlops.checks import OK, PROBLEM, UNKNOWN, Check

NOW = datetime(2027, 1, 10, 14, 17, tzinfo=UTC)
DAY = timedelta(days=1)


def check(state, key="data-drift", reason="Lyon is 3 °C too warm"):
    return Check(key, state, "The input data has drifted", reason)


class Repository:
    """Applies the actions to a list of issues, as GitHub would."""

    def __init__(self):
        self.issues, self.log = {}, []

    def run(self, state, now, key="data-drift"):
        actions = plan([check(state, key)], list(self.issues.values()), now)
        for action in actions:
            number = action.number or len(self.issues) + 1
            closed = self.issues[number].closed_at if action.kind == "mark" else None
            ours = self.issues[number].closed_by_us if action.kind == "mark" else False
            if action.kind == "close":
                closed, ours = now, True
            self.issues[number] = Issue(number, action.body, closed, ours)
        kinds = [action.kind for action in actions if action.kind != "mark"]
        self.log += kinds
        return kinds

    def close_by_hand(self, number, now):
        self.issues[number] = Issue(number, self.issues[number].body, now, False)


@pytest.fixture
def repository():
    return Repository()


def test_a_problem_opens_one_issue_and_the_next_runs_add_nothing(repository):
    assert repository.run(PROBLEM, NOW) == ["open"]
    assert repository.run(PROBLEM, NOW) == []
    assert repository.run(PROBLEM, NOW + 30 * DAY) == []


def test_an_issue_is_closed_with_a_comment_after_two_good_days(repository):
    repository.run(PROBLEM, NOW)
    assert repository.run(OK, NOW + DAY) == []
    assert repository.run(OK, NOW + DAY + timedelta(hours=1)) == []  # a second run by hand
    issues = list(repository.issues.values())
    (action,) = plan([check(OK, reason="back to normal")], issues, NOW + 2 * DAY)
    assert (action.kind, action.number) == ("close", 1)
    assert action.comment == "Solved: back to normal"


def test_a_problem_that_comes_and_goes_every_day_keeps_one_open_issue(repository):
    for day in range(30):
        repository.run(OK if day % 2 else PROBLEM, NOW + day * DAY)
    assert repository.log == ["open"]


@pytest.mark.parametrize("before", ["open", "calm"])
def test_unknown_never_opens_and_never_closes(repository, before):
    assert repository.run(UNKNOWN, NOW) == []
    repository.run(PROBLEM, NOW)
    if before == "calm":
        repository.run(OK, NOW + DAY)
    assert plan([check(UNKNOWN)], list(repository.issues.values()), NOW + 2 * DAY) == []


def test_a_problem_that_returns_soon_opens_the_same_issue_again(repository):
    for state, day in [(PROBLEM, 0), (OK, 1), (OK, 2), (PROBLEM, 5)]:
        repository.run(state, NOW + day * DAY)
    assert repository.log == ["open", "close", "reopen"]
    assert len(repository.issues) == 1
    # The good days before the return do not count for the next end.
    assert repository.run(OK, NOW + 6 * DAY) == []


def test_a_problem_that_returns_much_later_gets_a_new_issue(repository):
    for state, day in [(PROBLEM, 0), (OK, 1), (OK, 2), (PROBLEM, 40)]:
        repository.run(state, NOW + day * DAY)
    assert repository.log == ["open", "close", "open"]


def test_an_issue_closed_by_hand_stays_quiet_for_a_week_then_comes_back(repository):
    repository.run(PROBLEM, NOW)
    repository.close_by_hand(1, NOW)
    kinds = [repository.run(PROBLEM, NOW + day * DAY) for day in range(1, 9)]
    assert kinds == [[]] * 6 + [["reopen"], []]


def test_after_a_real_end_the_quiet_week_is_over(repository):
    repository.run(PROBLEM, NOW)
    repository.close_by_hand(1, NOW)
    for day in (1, 2):
        repository.run(OK, NOW + day * DAY)
    assert repository.run(PROBLEM, NOW + 3 * DAY) == ["reopen"]


def test_one_good_day_does_not_end_the_quiet_week(repository):
    repository.run(PROBLEM, NOW)
    repository.close_by_hand(1, NOW)
    kinds = [repository.run(OK if day % 2 else PROBLEM, NOW + day * DAY) for day in range(1, 7)]
    assert kinds == [[]] * 6


def test_an_issue_opened_again_by_a_person_is_closed_after_two_good_days(repository):
    for state, day in [(PROBLEM, 0), (OK, 1), (OK, 2)]:
        repository.run(state, NOW + day * DAY)
    repository.issues[1] = Issue(1, repository.issues[1].body)
    assert repository.run(OK, NOW + 10 * DAY) == []
    assert repository.run(OK, NOW + 11 * DAY) == ["close"]


def test_each_key_has_its_own_issue(repository):
    repository.run(PROBLEM, NOW)
    assert repository.run(PROBLEM, NOW, key="stale-data") == ["open"]
    assert repository.run(OK, NOW + DAY, key="live-forecast") == []


def test_a_test_problem_is_named_as_one_and_ends_at_once():
    (opened,) = plan([alerts.test_check(True)], [], NOW)
    assert opened.title == "[Alert] TEST: nothing is broken"
    issue = Issue(1, opened.body)
    assert plan([alerts.test_check(True)], [issue], NOW) == []
    (closed,) = plan([alerts.test_check(False)], [issue], NOW)
    assert closed.kind == "close"


@pytest.mark.parametrize(
    "body",
    [
        "",
        None,
        "The input data has drifted",
        "Look:\n<!-- elec-mlops-alert key=data-drift -->",
        "<!-- elec-mlops-alert key=data-drift --> and more",
    ],
)
def test_only_a_key_alone_on_the_first_line_counts(body):
    assert Issue(1, body).key is None


def test_github_line_endings_do_not_hide_the_key():
    assert Issue(1, "<!-- elec-mlops-alert key=data-drift -->\r\ntext").key == "data-drift"


def test_a_reason_cannot_add_html_or_notify_someone():
    reason = "<!-- elec-mlops-alert key=test --> @someone <img src=x>"
    (action,) = plan([check(PROBLEM, reason=reason)], [], NOW)
    text = action.body.split("\n", 1)[1]
    assert "<" not in text and "@" not in text
    assert Issue(1, action.body).key == "data-drift"
