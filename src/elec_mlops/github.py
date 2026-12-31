"""The few calls to GitHub that the alerts need. No decision is made here."""

from datetime import datetime

import requests
from elec_fr.api import DataError

from elec_mlops.alerts import Action, Issue

REPOSITORY = "Ghaith-Saidani/elec-fr-mlops"
API = f"https://api.github.com/repos/{REPOSITORY}"
# The account behind the token of a workflow. Nobody can sign in with it, and GitHub shows it as
# the author, so an issue written by a stranger is never taken for one of ours.
BOT = "github-actions[bot]"
PAGE = 100


class GitHub:
    def __init__(self, token: str | None, session: requests.Session | None = None):
        self.session = session or requests.Session()
        self.session.headers.update(
            {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        )
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def runs(self, workflow: str) -> list[dict]:
        """The last runs on `main`, the newest first."""
        answer = self._call(
            "GET", f"/actions/workflows/{workflow}/runs", params={"branch": "main", "per_page": 20}
        )
        return answer["workflow_runs"]

    def issues(self) -> list[Issue]:
        """Every issue of the workflow, open or closed. Fails rather than miss one."""
        found, page = [], 1
        while True:
            rows = self._call(
                "GET",
                "/issues",
                params={"creator": BOT, "state": "all", "per_page": PAGE, "page": page},
            )
            found += [row for row in rows if is_ours(row)]
            if len(rows) < PAGE:
                return [self._issue(row) for row in found]
            page += 1

    def _issue(self, row: dict) -> Issue:
        if row["state"] == "open":
            return Issue(row["number"], row["body"])
        # The list does not always say who closed an issue. The issue itself does.
        closer = self._call("GET", f"/issues/{row['number']}").get("closed_by") or {}
        return Issue(
            row["number"],
            row["body"],
            datetime.fromisoformat(row["closed_at"]),
            closer.get("login") == BOT,
        )

    def apply(self, action: Action) -> int:
        """Return the number of the issue."""
        if action.kind == "open":
            body = {"title": action.title, "body": action.body}
            return self._call("POST", "/issues", json=body)["number"]
        change = {"body": action.body}
        if action.kind == "close":
            change |= {"state": "closed", "state_reason": "completed"}
        elif action.kind == "reopen":
            change |= {"state": "open"}
        elif action.kind != "mark":
            raise ValueError(f"Unknown action {action.kind!r}")
        # The state first: if the comment then fails, the next run does not write it twice.
        self._call("PATCH", f"/issues/{action.number}", json=change)
        if action.comment:
            comment = {"body": action.comment}
            self._call("POST", f"/issues/{action.number}/comments", json=comment)
        return action.number

    def _call(self, method: str, path: str, **options):
        response = self.session.request(method, API + path, timeout=30, **options)
        if not response.ok:
            raise DataError(f"GitHub answered {response.status_code} to {method} {path}")
        return response.json()


def is_ours(row: dict) -> bool:
    author = row.get("user") or {}
    return (
        author.get("login") == BOT
        and author.get("type") == "Bot"
        and "pull_request" not in row
        and Issue(row["number"], row["body"]).key is not None
    )
