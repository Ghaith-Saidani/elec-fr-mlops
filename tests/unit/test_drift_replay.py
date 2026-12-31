import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest
from conftest import small_history
from elec_fr.api import DataError
from toys import TOY_NOON

from elec_mlops import drift, drift_replay, drift_report
from elec_mlops.backtest import backtest
from elec_mlops.chain import Chain
from elec_mlops.faults import CITIES, Fault, Raw
from elec_mlops.recipes import DAY, RIDGE

START = pd.Timestamp("2025-04-09")
HOLIDAYS = pd.Series(pd.to_datetime(["2025-01-01", "2025-05-01"]))


@pytest.fixture(scope="module")
def raw() -> Raw:
    hours = small_history(days=130, not_measured_from="2025-05-10")
    noise = np.random.default_rng(1).normal(scale=0.5, size=(2, len(hours), len(CITIES)))
    base = hours[["temperature_forecast_c"]].to_numpy()
    forecast, latest = (pd.DataFrame(base + n, hours.index, CITIES).round(1) for n in noise)
    return Raw(hours, forecast, latest)


def moved(before: pd.DataFrame, after: pd.DataFrame, raw: Raw) -> tuple[float, float]:
    """Largest change before and after the start of the fault."""
    change = (after - before).abs().max(axis=1)
    faulty = raw.hours["local_date"] >= START
    return change[~faulty].max(), change[faulty].max()


@pytest.mark.parametrize(
    ("fault", "forecast", "latest"),
    [
        (Fault("offset", 2), 2, 0),
        (Fault("offset one city", -2), 2, 0),
        (Fault("offset everywhere", 2), 2, 2),
    ],
)
def test_offsets_touch_the_right_values_only(raw, fault, forecast, latest):
    wrong = fault.apply(raw, START, "Lyon")
    assert moved(raw.forecast, wrong.forecast, raw) == pytest.approx((0, forecast))
    assert moved(raw.latest, wrong.latest, raw) == pytest.approx((0, latest))
    assert wrong.hours is raw.hours
    if fault.kind == "offset one city":
        assert wrong.forecast.drop(columns="Lyon").equals(raw.forecast.drop(columns="Lyon"))


def test_a_stuck_sensor_keeps_its_first_value(raw):
    faulty = raw.hours["local_date"] >= START
    one = Fault("stuck one city").apply(raw, START, "Lyon").forecast[faulty].nunique()
    assert one["Lyon"] == 1
    assert (one.drop("Lyon") > 1).all()
    assert (Fault("stuck").apply(raw, START, "Lyon").forecast[faulty].nunique() == 1).all()


def test_level_and_status_change_the_measured_demand_only(raw):
    faulty = raw.hours["local_date"] >= START
    level = Fault("level", 5).apply(raw, START, "Lyon").hours
    ratio = level["demand_mw"] / raw.hours["demand_mw"]
    assert ratio[~faulty].dropna().eq(1).all()
    assert ratio[faulty].dropna().to_numpy() == pytest.approx(1.05)
    assert level["rte_forecast_mw"].equals(raw.hours["rte_forecast_mw"])
    status = Fault("status", -1).apply(raw, START, "Lyon").hours["data_status"]
    assert set(status[faulty]) == {"real_time"}
    assert set(status[~faulty]) == {"final"}


@pytest.mark.parametrize("fault", [None, Fault("offset", 3), Fault("level", 5)])
def test_the_chain_gives_the_forecasts_of_the_backtest(raw, fault, monkeypatch):
    """The backtest cuts the data before each forecast. The chain does not, so compare them."""
    monkeypatch.setattr(Chain, "accepts", lambda *_: True)  # the backtest has no rules
    chain = Chain(RIDGE, raw.with_temperature())
    if fault:
        wrong = fault.apply(raw, START, "Lyon")
        chain = Chain(RIDGE, wrong.with_temperature(), chain)
    first = pd.Timestamp("2025-04-01")  # a Tuesday, the first day of each new model
    ours, refused = chain.run(first, first + 27 * DAY)
    theirs = backtest(RIDGE, chain.hours, first, first + 27 * DAY)
    assert refused == 0
    assert ours["forecast_mw"].notna().all()
    assert (ours["forecast_mw"] - theirs["forecast_mw"]).abs().max() < 1e-6


def test_a_refused_refresh_keeps_the_old_model(raw, monkeypatch):
    monkeypatch.setattr(Chain, "accepts", lambda *_: False)
    chain = Chain(RIDGE, raw.with_temperature())
    ours, refused = chain.run(START, START + 27 * DAY)
    first_sunday = pd.Timestamp("2025-04-06")
    old = chain.forecast(chain.model(first_sunday), START, START + 27 * DAY)
    assert refused == 4
    assert (ours["forecast_mw"] - old).abs().max() < 1e-6


def test_a_large_fault_is_refused_by_the_refresh_rules(raw):
    clean = Chain(RIDGE, raw.with_temperature())
    sunday = pd.Timestamp("2025-04-20")
    wrong = Fault("level", 40).apply(raw, START, "Lyon")
    assert not Chain(RIDGE, wrong.with_temperature(), clean).accepts(sunday, sunday - 7 * DAY)


def test_the_chain_refuses_a_noon_recipe(raw):
    with pytest.raises(DataError, match="midnight"):
        Chain(TOY_NOON, raw.with_temperature())


def test_every_new_alert_counts():
    states = pd.Series(["alert", "ok", "alert", "alert", "warning", "alert"], range(6))
    assert drift_replay.episodes(states) == [(0, 0), (2, 3), (5, 5)]


def test_limits_are_searched_from_the_top(monkeypatch):
    """A very low limit gives one endless alert. That must not look like few alerts."""
    scores = pd.Series([1.5, 9, 1.5, 5, 1.5, 4, 1.5, 3, 1.5, 2.5, 1.5])

    def states_of(limits):
        return (scores >= limits["alert"]).map({True: drift.ALERT, False: drift.OK})

    monkeypatch.setattr(drift_replay, "MAX_WARNINGS", 4)
    limits = {}
    drift_replay._choose(limits, states_of)
    assert limits == {"alert": 3.1, "warning": 2.6}


def test_ranges_stay_honest_when_nothing_happened():
    low, high = drift_replay.rate_range(0, 12)
    assert low == 0
    assert high == pytest.approx(3.69 / 12, abs=0.01)
    low, high = drift_replay.share_range(0, 72, 12)
    assert low == 0
    assert high == pytest.approx(0.26, abs=0.01)  # 0.05 if the 72 trials were independent
    assert drift_replay.share_range(72, 72, 12)[1] == 1


NOW = datetime(2025, 5, 10, 11, tzinfo=UTC)


def report(raw, errors=None, now=NOW) -> dict:
    empty = pd.DataFrame({"mae": [], "bias": []}, pd.DatetimeIndex([]))
    result = drift_report.build(raw, empty if errors is None else errors, HOLIDAYS, now)
    json.dumps(result, allow_nan=False)
    return result


def test_the_report_has_a_state_a_reason_and_a_date_for_each_detector(raw):
    result = report(raw)
    assert list(result) == ["data_drift", "performance_drift", "data_status"]
    parts = [*result.values(), *result["data_drift"]["parts"].values()]
    for part in parts:
        assert part["state"] in drift.SEVERITY
        assert part["reason"]
    assert result["data_drift"]["date"] == "2025-05-09"
    assert result["data_status"]["status"] == "final"


def test_performance_is_unknown_without_enough_live_days(raw):
    assert report(raw)["performance_drift"]["state"] == drift.UNKNOWN
    few = pd.DataFrame({"mae": 900.0, "bias": 0.0}, pd.date_range("2025-05-04", "2025-05-09"))
    result = report(raw, few)["performance_drift"]
    assert (result["state"], result["scored_days"]) == (drift.UNKNOWN, 6)
    many = pd.DataFrame({"mae": 9_000.0, "bias": 0.0}, pd.date_range("2025-04-20", "2025-05-09"))
    assert report(raw, many)["performance_drift"]["state"] == drift.ALERT


def test_old_data_says_nothing_about_today(raw):
    result = report(raw, now=datetime(2025, 5, 20, tzinfo=UTC))
    assert result["data_drift"]["state"] == drift.UNKNOWN
    assert "2025-05-09" in result["data_drift"]["reason"]


def test_a_fault_reaches_the_report_with_its_first_day(raw):
    wrong = Fault("offset", 6).apply(raw, pd.Timestamp("2025-05-07"), "Lyon")
    part = report(wrong)["data_drift"]
    assert (part["state"], part["since"]) == (drift.ALERT, "2025-05-07")
    assert part["parts"]["temperature"]["state"] == drift.ALERT


def test_the_command_writes_the_file(raw, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "state"
    with pytest.raises(DataError, match="state-clone"):
        drift_report.run(folder, tmp_path / "drift.json", NOW)
    (folder / "live").mkdir(parents=True)
    rows = raw.hours[raw.hours["local_date"] == "2025-05-09"]
    table = rows.assign(forecast_mw=rows["demand_mw"] + 100)
    table.to_csv(folder / "live" / "2025-05.csv", index=False)
    monkeypatch.setattr(drift_report, "latest_data_commit", lambda: "d" * 40)
    monkeypatch.setattr(drift_report, "fetch_holidays", lambda: HOLIDAYS)
    monkeypatch.setattr(drift_report, "fetch_data", lambda commit: None)
    monkeypatch.setattr(drift_report, "read_raw", lambda data, holidays: raw)
    drift_report.run(folder, tmp_path / "drift.json", NOW)
    saved = json.loads((tmp_path / "drift.json").read_text(encoding="utf-8"))
    assert saved == json.loads(capsys.readouterr().out)
    assert saved["schema"] == 1
    assert saved["detectors"]["performance_drift"]["scored_days"] == 1
    errors = drift_report.live_errors(folder, raw.hours)
    assert errors.iloc[0].tolist() == pytest.approx([100, 100])
