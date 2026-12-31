"""The two commands, from files to files, with an invented GitHub."""

import json
from datetime import UTC, datetime

import pytest
from conftest import DATA_COMMIT

from elec_mlops import __main__, watch
from elec_mlops.__main__ import main
from elec_mlops.alerts import Issue

NOW = datetime(2025, 3, 30, 14, 17, tzinfo=UTC)
RUN = {"status": "completed", "conclusion": "success", "created_at": "2025-03-30T10:00:00Z"}


class FakeGitHub:
    found, applied = [], []

    def __init__(self, token):
        pass

    def runs(self, workflow):
        return [RUN]

    def issues(self):
        return self.found

    def apply(self, action):
        self.applied.append(action)
        return len(self.applied)


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setattr(watch, "GitHub", FakeGitHub)
    monkeypatch.setattr(FakeGitHub, "found", [])
    monkeypatch.setattr(FakeGitHub, "applied", [])
    return FakeGitHub


@pytest.fixture
def state(history, tmp_path):
    """One champion, and one live day whose demand is known."""
    folder = tmp_path / "state"
    options = ["--state", str(folder), "--data-commit", DATA_COMMIT]
    main(["train", "--last-training-day", "2025-03-28", *options])
    (folder / "live").mkdir()
    rows = history[history["local_date"] == "2025-03-29"]
    rows.assign(
        forecast_mw=rows["demand_mw"] + 1_234, model_version=1, made_at_utc="2025-03-28T11:40:00"
    ).to_csv(folder / "live" / "2025-03.csv", index=False)
    return folder


def write_report(folder):
    entry = {"state": "alert", "reason": "too warm", "date": "2025-03-29", "since": "2025-03-29"}
    names = ("data_drift", "performance_drift", "data_status")
    report = {"made_at_utc": "x", "data_commit": DATA_COMMIT}
    report["detectors"] = {name: entry for name in names}
    (folder / "drift.json").write_text(json.dumps(report), encoding="utf-8")


def check(state, folder):
    watch.check(state, folder / "drift.json", folder / "checks.json", folder / "site", NOW)
    saved = json.loads((folder / "checks.json").read_text(encoding="utf-8"))
    return {item["key"]: item["state"] for item in saved["checks"]}


def test_check_writes_the_problems_and_both_pages(state, tmp_path, github):
    write_report(tmp_path)
    found = check(state, tmp_path)
    assert found["data-drift"] == "problem"
    assert found["live-forecast"] == "problem"  # none for 30 March
    english = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    french = (tmp_path / "site" / "fr" / "index.html").read_text(encoding="utf-8")
    assert "1,234" in english and "ridge-v1" in english
    assert "1\u202f234" in french
    metrics = (tmp_path / "site" / "metrics.txt").read_text(encoding="utf-8")
    assert 'forecast="ours",window="7d"' in metrics


def test_a_page_is_still_made_when_the_drift_command_failed(state, tmp_path, github):
    assert check(state, tmp_path)["drift-check"] == "problem"
    page = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "could not be read" in page


def test_alert_applies_the_plan_and_a_dry_run_does_not(state, tmp_path, github, capsys):
    write_report(tmp_path)
    check(state, tmp_path)
    file = tmp_path / "checks.json"
    watch.alert(file, test_problem=True, dry_run=True, now=NOW)
    assert github.applied == []
    watch.alert(file, test_problem=True, dry_run=False, now=NOW)
    assert "test" in {action.key for action in github.applied}
    assert {action.kind for action in github.applied} == {"open"}

    # The next run finds these issues and adds none.
    github.found = [Issue(n, action.body) for n, action in enumerate(github.applied)]
    github.applied = []
    watch.alert(file, test_problem=True, dry_run=False, now=NOW)
    assert github.applied == []
    assert "Nothing to do" in capsys.readouterr().out


def test_old_checks_are_refused(tmp_path, monkeypatch):
    file = tmp_path / "checks.json"
    file.write_text('{"made_at_utc": "2025-01-01T00:00:00Z", "checks": []}', encoding="utf-8")
    with pytest.raises(SystemExit, match="old"):
        main(["alert", "--checks", str(file)])


def test_the_options_reach_the_commands(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(__main__.watch, "alert", lambda *arguments: seen.append(arguments[:3]))
    main(["alert", "--test-problem", "--checks", str(tmp_path)])
    assert seen == [(tmp_path, True, False)]
