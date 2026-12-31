"""The commands of the alerts and of the status page. The rules are in checks.py and alerts.py."""

import json
import os
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

from elec_fr.api import DataError

from elec_mlops import alerts, checks, live, live_metrics, status_page, train
from elec_mlops.github import GitHub

MAX_AGE = timedelta(hours=6)
TIME = alerts.TIME


def check(folder: Path, drift_file: Path, output: Path, site: Path, now: datetime) -> None:
    """Write the checks to `output`, and the status page to the folder `site`."""
    if not folder.exists():
        raise DataError(f"{folder} does not exist: run state-clone first")
    # No file means that the drift command failed. That is one of the problems to report.
    report = json.loads(drift_file.read_text(encoding="utf-8")) if drift_file.exists() else None
    github = GitHub(os.environ.get("GH_TOKEN"))
    runs = {job.workflow: github.runs(job.workflow) for job in checks.JOBS}
    days = status_page.live_days(live.read(folder))
    found = checks.check_all(report, days, runs, now)
    result = {"made_at_utc": f"{now:{TIME}}", "checks": [asdict(item) for item in found]}
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for item in found:
        print(f"{item.state:<8} {item.key:<18} {item.reason}")

    measured = train.load(report["data_commit"]) if report else None
    view = status_page.collect(folder, report, measured, found, now)
    status_page.write(view, site)
    text = live_metrics.render(view)
    (site / live_metrics.FILE).write_text(text, encoding="utf-8", newline="\n")


def alert(file: Path, test_problem: bool, dry_run: bool, now: datetime) -> None:
    """Bring the issues of the repository in line with the checks."""
    saved = json.loads(file.read_text(encoding="utf-8"))
    age = now - datetime.fromisoformat(saved["made_at_utc"])
    if age > MAX_AGE:
        # An old run started again by hand must not report old problems.
        raise DataError(f"These checks are {age} old: start a new run instead")
    found = [checks.Check(**item) for item in saved["checks"]]
    github = GitHub(os.environ.get("GH_TOKEN"))
    actions = alerts.plan([*found, alerts.test_check(test_problem)], github.issues(), now)
    for action in actions:
        number = action.number if dry_run else github.apply(action)
        print(f"{action.kind} {action.key}: issue {number or '(new)'}")
    if not actions:
        print("Nothing to do")
