from datetime import UTC, datetime

import pytest
import requests
from elec_fr.api import DataError

from elec_mlops.alerts import Action, header
from elec_mlops.github import API, BOT, GitHub

BODY = header("data-drift", None) + "\ntext"


def row(number, login=BOT, kind="Bot", body=BODY, **more):
    user = {"login": login, "type": kind}
    return {"number": number, "user": user, "body": body, "state": "open"} | more


class FakeSession:
    """Answers from a list, and remembers what was asked."""

    def __init__(self, *answers, status=200):
        self.headers, self.asked, self.answers, self.status = {}, [], list(answers), status

    def request(self, method, url, timeout, **options):
        self.asked.append((method, url.removeprefix(API), options.get("json")))
        response = requests.Response()
        response.status_code = self.status
        answer = self.answers.pop(0) if self.answers else {"number": 5}
        response.json = lambda: answer
        return response


def test_an_issue_of_a_stranger_is_ignored_even_with_the_hidden_key():
    rows = [
        row(1, "stranger", "User"),
        row(2, BOT, "User"),
        row(3, body="no key"),
        row(4, pull_request={}),
        row(5, body=None),
        row(6),
    ]
    assert [issue.number for issue in GitHub(None, FakeSession(rows)).issues()] == [6]


@pytest.mark.parametrize(("closer", "ours"), [({"login": BOT}, True), ({"login": "me"}, False)])
def test_who_closed_an_issue_is_read_from_the_issue(closer, ours):
    closed = row(1, state="closed", closed_at="2027-01-10T14:17:00Z")
    (issue,) = GitHub(None, FakeSession([closed], closed | {"closed_by": closer})).issues()
    assert issue.closed_at == datetime(2027, 1, 10, 14, 17, tzinfo=UTC)
    assert issue.closed_by_us is ours


def test_every_page_of_issues_is_read():
    session = FakeSession([row(n) for n in range(100)], [row(100)])
    assert len(GitHub(None, session).issues()) == 101


def test_open_close_reopen_and_mark():
    session = FakeSession()
    github = GitHub("secret", session)
    assert github.apply(Action("open", "k", title="T", body="B")) == 5
    github.apply(Action("close", "k", 7, body="B", comment="Solved"))
    github.apply(Action("reopen", "k", 7, body="B", comment="Back"))
    github.apply(Action("mark", "k", 7, body="B"))
    assert session.asked == [
        ("POST", "/issues", {"title": "T", "body": "B"}),
        ("PATCH", "/issues/7", {"body": "B", "state": "closed", "state_reason": "completed"}),
        ("POST", "/issues/7/comments", {"body": "Solved"}),
        ("PATCH", "/issues/7", {"body": "B", "state": "open"}),
        ("POST", "/issues/7/comments", {"body": "Back"}),
        ("PATCH", "/issues/7", {"body": "B"}),
    ]


def test_an_error_of_github_stops_everything():
    with pytest.raises(DataError, match="403"):
        GitHub(None, FakeSession([], status=403)).issues()
