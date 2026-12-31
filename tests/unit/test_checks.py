from datetime import UTC, datetime

import pandas as pd
import pytest

from elec_mlops import checks
from elec_mlops.checks import OK, PROBLEM, UNKNOWN

NOW = datetime(2027, 1, 10, 14, 17, tzinfo=UTC)
DAYS = list(pd.date_range("2027-01-01", "2027-01-11"))


def report(state="ok", last="2027-01-09"):
    entry = {"state": state, "reason": "because", "date": last, "since": last}
    return {
        "made_at_utc": "2027-01-10T14:15:00Z",
        "detectors": {
            "data_drift": entry,
            "performance_drift": entry,
            "data_status": entry | {"status": "real_time"},
        },
    }


def finished(created_at, conclusion="success"):
    return {
        "status": "completed",
        "conclusion": conclusion,
        "created_at": created_at,
        "html_url": "https://github.com/run/1",
    }


RUNS = {
    "daily-forecast.yml": [finished("2027-01-10T11:37:00Z")],
    "weekly-training.yml": [finished("2027-01-04T09:43:00Z")],
}


def states(report=None, days=DAYS, runs=RUNS, now=NOW):
    return {check.key: check.state for check in checks.check_all(report, days, runs, now)}


def test_a_normal_day_has_no_problem():
    assert set(states(report()).values()) == {OK}


@pytest.mark.parametrize(
    ("state", "expected"),
    [("ok", OK), ("warning", OK), ("alert", PROBLEM), ("unknown", UNKNOWN), ("new", UNKNOWN)],
)
def test_only_an_alert_of_a_detector_is_a_problem(state, expected):
    result = states(report(state))
    assert result["data-drift"] == result["performance-drift"] == expected
    assert result["stale-data"] == OK  # the status of the data is only information


def test_without_a_drift_report_its_checks_are_unknown_not_ok():
    result = states(None)
    assert result["drift-check"] == PROBLEM
    assert result["data-drift"] == result["performance-drift"] == result["stale-data"] == UNKNOWN


@pytest.mark.parametrize(("last", "expected"), [("2027-01-07", OK), ("2027-01-06", PROBLEM)])
def test_data_is_stale_after_three_days(last, expected):
    assert states(report(last=last))["stale-data"] == expected


def test_a_forecast_that_is_missing_for_today_is_lost():
    days = [day for day in DAYS if day != pd.Timestamp("2027-01-10")]
    assert states(report(), days)["live-forecast"] == PROBLEM
    assert checks.missing_days(days, NOW) == [pd.Timestamp("2027-01-10")]
    # The next day has one again: the issue can end, but the day stays in the list.
    later = datetime(2027, 1, 11, 9, tzinfo=UTC)
    assert states(report(), days, now=later)["live-forecast"] == OK
    assert checks.missing_days(days, later) == [pd.Timestamp("2027-01-10")]


def test_tomorrow_may_still_come():
    days = DAYS[:-1]  # up to today
    assert states(report(), days)["live-forecast"] == OK
    assert checks.missing_days(days, NOW) == []


def test_today_is_the_day_in_paris():
    just_after_midnight = datetime(2027, 1, 11, 23, 30, tzinfo=UTC)  # 12 January in Paris
    assert states(report(), now=just_after_midnight)["live-forecast"] == PROBLEM


def test_nothing_is_missing_before_the_first_live_day():
    assert states(report(), now=datetime(2026, 12, 31, 4, tzinfo=UTC))["live-forecast"] == OK
    assert states(report(), days=[])["live-forecast"] == PROBLEM
    assert checks.missing_days([], NOW) == []


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "cancelled", "startup_failure"])
def test_the_newest_finished_run_decides(conclusion):
    runs = RUNS | {
        "daily-forecast.yml": [
            {"status": "in_progress", "conclusion": None},
            finished("2027-01-10T13:00:00Z", "skipped"),
            finished("2027-01-10T11:37:00Z", conclusion),
            finished("2027-01-09T11:37:00Z"),
        ]
    }
    assert states(report(), runs=runs)["daily-job"] == PROBLEM
    runs["daily-forecast.yml"].insert(0, finished("2027-01-10T14:00:00Z"))
    assert states(report(), runs=runs)["daily-job"] == OK


@pytest.mark.parametrize(
    ("job", "workflow", "created_at", "expected"),
    [
        # Yesterday's run was the last: today's can still start late.
        ("daily-job", "daily-forecast.yml", "2027-01-09T11:37:00Z", OK),
        ("daily-job", "daily-forecast.yml", "2027-01-08T11:37:00Z", PROBLEM),
        ("weekly-job", "weekly-training.yml", "2027-01-03T09:43:00Z", OK),
        ("weekly-job", "weekly-training.yml", "2026-12-28T09:43:00Z", PROBLEM),
    ],
)
def test_a_job_that_stops_running_is_late(job, workflow, created_at, expected):
    runs = RUNS | {workflow: [finished(created_at)]}
    assert states(report(), runs=runs)[job] == expected


def test_a_job_without_any_finished_run_is_unknown():
    assert states(report(), runs=RUNS | {"weekly-training.yml": []})["weekly-job"] == UNKNOWN
