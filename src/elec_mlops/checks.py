"""What is wrong right now? One answer per possible problem, always for the same list of keys.

Everything is judged from the data and from the history of runs, never from the time at which this
check was planned: GitHub can start a scheduled job hours late.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

from elec_mlops.drift_report import MAX_AGE
from elec_mlops.recipes import DAY, PARIS

OK = "ok"
PROBLEM = "problem"
UNKNOWN = "unknown"  # nobody can tell, so it neither opens nor closes an issue

DRIFT = {
    "data_drift": "The input data has drifted",
    "performance_drift": "The live errors are larger than expected",
}


@dataclass(frozen=True)
class Job:
    """A scheduled workflow. `max_age` is one period plus room for a late start."""

    key: str
    workflow: str
    name: str
    max_age: timedelta


JOBS = (
    Job("daily-job", "daily-forecast.yml", "daily forecast", timedelta(hours=36)),
    Job("weekly-job", "weekly-training.yml", "weekly training", timedelta(days=8)),
)


@dataclass(frozen=True)
class Check:
    key: str  # never changes: an open issue is recognised by it
    state: str
    title: str
    reason: str


def check_all(
    report: dict | None, live_days: list[pd.Timestamp], runs: dict[str, list[dict]], now: datetime
) -> list[Check]:
    """`report` is None if the drift command failed. `runs` has the newest run of a job first."""
    today = pd.Timestamp(now).tz_convert(PARIS).tz_localize(None).normalize()
    return [
        drift_ran(report),
        *(drift_state(report, name) for name in DRIFT),
        stale_data(report, today),
        live_forecast(live_days, today),
        *(job_state(job, runs[job.workflow], now) for job in JOBS),
    ]


def drift_ran(report: dict | None) -> Check:
    title = "The public data could not be checked"
    if report is None:
        return Check("drift-check", PROBLEM, title, "the drift command failed: read its log")
    return Check("drift-check", OK, title, f"checked at {report['made_at_utc']}")


def drift_state(report: dict | None, name: str) -> Check:
    key = name.replace("_", "-")
    if report is None:
        return Check(key, UNKNOWN, DRIFT[name], "no drift report")
    detector = report["detectors"][name]
    # A warning is no reason for an issue, and it ends one: the detector left its alert state.
    states = {"alert": PROBLEM, "ok": OK, "warning": OK}
    return Check(key, states.get(detector["state"], UNKNOWN), DRIFT[name], detector["reason"])


def stale_data(report: dict | None, today: pd.Timestamp) -> Check:
    key, title = "stale-data", "The public data is not updated any more"
    if report is None or not report["detectors"]["data_status"]["date"]:
        return Check(key, UNKNOWN, title, "no drift report")
    last = pd.Timestamp(report["detectors"]["data_status"]["date"])
    age = (today - last).days
    state = PROBLEM if age > MAX_AGE else OK
    return Check(
        key,
        state,
        title,
        f"last complete day {last:%Y-%m-%d}, {age} day{'' if age == 1 else 's'} ago",
    )


def live_forecast(days: list[pd.Timestamp], today: pd.Timestamp) -> Check:
    """Only today counts. A forecast of today is stored yesterday or never, so if it is missing
    now, it is lost, however late the daily job is."""
    key, title = "live-forecast", "A live forecast is missing"
    if not days:
        return Check(key, PROBLEM, title, "no live forecast was ever stored")
    if today < min(days):
        return Check(key, OK, title, f"the first live day is {min(days):%Y-%m-%d}")
    if today not in days:
        text = f"no forecast was stored for {today:%Y-%m-%d}. It stays missing for good"
        return Check(key, PROBLEM, title, text)
    return Check(key, OK, title, f"today has one, and the last one is for {max(days):%Y-%m-%d}")


def missing_days(days: list[pd.Timestamp], now: datetime) -> list[pd.Timestamp]:
    """Live days that were lost, from the first live day up to today."""
    if not days:
        return []
    today = pd.Timestamp(now).tz_convert(PARIS).tz_localize(None).normalize()
    return [
        day for day in pd.date_range(min(days), max(today, max(days)), freq=DAY) if day not in days
    ]


def job_state(job: Job, runs: list[dict], now: datetime) -> Check:
    title = f"The {job.name} job failed or is late"
    finished = [
        run for run in runs if run["status"] == "completed" and run["conclusion"] != "skipped"
    ]
    if not finished:
        return Check(job.key, UNKNOWN, title, "no finished run")
    newest = finished[0]
    if newest["conclusion"] != "success":
        text = f"the last run ended with '{newest['conclusion']}': {newest['html_url']}"
        return Check(job.key, PROBLEM, title, text)
    started = pd.Timestamp(newest["created_at"])
    text = f"last success started at {started:%Y-%m-%d %H:%M} UTC"
    if now - started > job.max_age:
        return Check(job.key, PROBLEM, title, f"{text}, and nothing finished since")
    return Check(job.key, OK, title, text)
