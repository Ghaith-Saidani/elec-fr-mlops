import numpy as np
import pandas as pd
import pytest
from elec_fr.open_meteo import CITIES

from elec_mlops import drift

LIMITS = {
    "spread": {name: {"1": 1.0, "7": 0.5} for name in ("Paris", "Lille", "demand")},
    "warning": 2.0,
    "alert": 3.0,
    "repeated_hours_warning": 11,
    "repeated_hours_alert": 13,
}
ERRORS = {
    "spread": {"mae": {"3": 1.0, "14": 1.0}, "bias": {"3": 1.0, "14": 1.0}},
    "warning": 2.0,
    "alert": 3.0,
    "reference": {
        name: {
            "days": 40,
            "mae": {"mean": mae, "deviation": 300.0},
            "bias": {"mean": 0.0, "deviation": 600.0},
        }
        for name, mae in {"mild": 800.0, "cold": 1_800.0, "holiday": 1_500.0}.items()
    },
}
DAYS = pd.date_range("2025-03-01", periods=120)


def gaps(**columns) -> pd.DataFrame:
    noise = np.random.default_rng(0).normal(scale=0.3, size=(len(DAYS), len(columns)))
    return pd.DataFrame(noise, DAYS, list(columns)) + pd.DataFrame(columns, DAYS)


def no_repeats() -> pd.DataFrame:
    return pd.DataFrame({"Paris": 2, "Lille": 2}, DAYS)


def test_a_season_is_not_drift():
    # The gap of Marseille really moves by about 2 °C between winter and summer.
    slow = np.linspace(-2, 0, len(DAYS))
    result = drift.gap_drift(gaps(Paris=slow, Lille=0.0), LIMITS, "°C")
    assert set(result["state"].iloc[14:]) == {drift.OK}


def test_no_state_without_enough_days_before():
    result = drift.gap_drift(gaps(Paris=0.0), LIMITS, "°C")
    assert (result["state"].iloc[:14] == drift.UNKNOWN).all()
    assert result["state"].iloc[14] == drift.OK


def test_a_large_offset_is_found_on_its_first_day_and_never_becomes_normal():
    step = np.where(DAYS >= "2025-05-01", 4.0, 0.0)
    result = drift.gap_drift(gaps(Paris=step, Lille=0.0), LIMITS, "°C")
    assert result.at[pd.Timestamp("2025-04-30"), "state"] == drift.OK
    after = result.loc["2025-05-01":]
    assert (after["state"] == drift.ALERT).all()
    assert "Paris" in after["reason"].iloc[0]


def test_an_alert_ends_when_the_fault_ends():
    both = (DAYS >= "2025-05-01") & (DAYS < "2025-05-20")
    result = drift.gap_drift(gaps(Paris=np.where(both, 4.0, 0.0)), LIMITS, "°C")
    assert result.at[pd.Timestamp("2025-05-19"), "state"] == drift.ALERT
    assert (result.loc["2025-05-28":, "state"] == drift.OK).all()


def test_a_missing_day_is_unknown_not_ok():
    table = gaps(Paris=0.0)
    table.loc["2025-05-01"] = np.nan
    result = drift.gap_drift(table, LIMITS, "°C")
    assert result.at[pd.Timestamp("2025-05-01"), "state"] == drift.UNKNOWN


def test_a_stuck_sensor_is_found_even_if_the_gap_does_not_move():
    repeated = no_repeats()
    repeated.loc["2025-05-01":, "Lille"] = 24
    repeated.loc["2025-04-15", "Paris"] = 12
    result = drift.temperature_drift(gaps(Paris=0.0, Lille=0.0), repeated, LIMITS)
    assert result.at[pd.Timestamp("2025-04-15"), "state"] == drift.WARNING
    assert result.at[pd.Timestamp("2025-05-01"), "state"] == drift.ALERT
    assert "Lille: the same temperature for 24 hours" in result.at[DAYS[-1], "reason"]


def test_repeated_hours():
    table = pd.DataFrame({"Paris": [1.0, 1.0, 1.0, 2.0, np.nan, np.nan, 2.0]})
    assert drift.repeated_hours(table)["Paris"].tolist() == [1, 2, 3, 1, 0, 0, 1]


def test_a_change_of_status_is_never_demand_drift():
    level = pd.Series(np.where(DAYS >= "2025-05-01", -8.0, 0.0), DAYS)
    table = gaps(demand=level)["demand"]
    same = pd.Series("final", DAYS)
    changed = same.where(DAYS < "2025-05-01", "real_time")
    assert (drift.demand_drift(table, LIMITS, same)["state"] == drift.ALERT).any()
    result = drift.demand_drift(table, LIMITS, changed)["state"]
    assert drift.ALERT not in set(result)
    assert (result.loc["2025-05-01":"2025-05-14"] == drift.UNKNOWN).all()
    assert (result.loc["2025-05-15":] == drift.OK).all()


def errors(mae, bias=0.0) -> pd.DataFrame:
    return pd.DataFrame({"mae": mae, "bias": bias}, DAYS, dtype=float)


def performance(table: pd.DataFrame, group="mild") -> pd.Series:
    groups = pd.Series(group, DAYS)
    return drift.performance_drift(table, groups, ERRORS["reference"], ERRORS)["state"]


def test_a_large_error_is_normal_on_a_cold_day_and_not_on_a_mild_one():
    table = errors(1_800.0)
    assert performance(table, "cold").iloc[-1] == drift.OK
    assert performance(table, "mild").iloc[-1] == drift.ALERT


def test_a_better_model_is_not_drift_but_a_bias_is_in_both_directions():
    assert performance(errors(100.0)).iloc[-1] == drift.OK
    for bias in (-1_500, 1_500):
        assert performance(errors(800.0, bias)).iloc[-1] == drift.ALERT


def test_performance_is_unknown_with_few_live_days():
    table = errors(5_000.0)
    result = performance(table)
    assert set(result.iloc[:13]) == {drift.UNKNOWN}
    assert result.iloc[13] == drift.ALERT
    # Fourteen days in total are not enough if they are spread over months.
    assert set(performance(table.iloc[::5])) == {drift.UNKNOWN}


def test_conditions_and_reference():
    hours = pd.DataFrame(
        {
            "local_date": pd.date_range("2025-07-10", periods=6),
            "temperature_forecast_c": [4.0, 9.0, 15.0, 15.0, 15.0, 25.0],
        }
    )
    groups = drift.conditions(hours, pd.Series([pd.Timestamp("2025-07-14")]))
    assert groups.tolist() == ["cold", "cool", "mild", "holiday", "holiday", "holiday"]
    table = pd.DataFrame({"mae": [10.0, 20.0], "bias": [-5.0, 5.0]}, groups.index[3:5])
    reference = drift.error_reference(table, groups)
    assert reference["holiday"]["mae"] == {"mean": 15.0, "deviation": 7.1}


def test_status_is_information_only():
    status = pd.Series("final", DAYS)
    status.loc["2025-05-01":] = "real_time"
    status.iloc[-1] = "other"
    result = drift.data_status(status)
    assert result.at[pd.Timestamp("2025-05-03"), "reason"] == (
        "real_time since 2025-05-01, final before"
    )
    assert set(result["state"]) == {drift.OK, drift.UNKNOWN}


def test_the_least_reliable_status_describes_the_day():
    hours = pd.DataFrame(
        {
            "local_date": pd.to_datetime(["2025-05-01"] * 2 + ["2025-05-02"] * 2),
            "demand_mw": 1.0,
            "data_status": ["final", "real_time", "final", "surprise"],
        }
    )
    assert drift.daily_status(hours).tolist() == ["real_time", "other"]


def test_the_most_serious_state_wins():
    def one(state, reason):
        return pd.DataFrame({"state": [state], "reason": [reason]}, DAYS[:1])

    result = drift.worst(one(drift.OK, "a"), one(drift.UNKNOWN, "b"))
    assert result.iloc[0].tolist() == [drift.UNKNOWN, "b"]
    result = drift.worst(one(drift.ALERT, "a"), one(drift.UNKNOWN, "b"), one(drift.ALERT, "c"))
    assert result.iloc[0].tolist() == [drift.ALERT, "a; c"]


def test_the_committed_limits_were_chosen_on_2025_and_cover_every_series():
    limits = drift.read_limits()
    assert limits["tuned_on"] == "2025"
    assert set(limits["temperature"]["spread"]) == {*CITIES, drift.FRANCE}
    assert set(limits["performance"]["reference"]) == {"cold", "cool", "holiday", "mild", "warm"}
    for part in ("temperature", "demand", "performance"):
        assert 1 <= limits[part]["warning"] <= limits[part]["alert"]
    assert limits["temperature"]["repeated_hours_alert"] < 24


def test_daily_gaps_need_most_hours_of_a_day():
    local = pd.date_range("2025-05-01", periods=48, freq="h")
    hours = pd.DataFrame(
        {"local_date": local.normalize(), "demand_mw": 51_000.0, "rte_forecast_mw": 50_000.0}
    )
    hours.loc[24:30, "demand_mw"] = np.nan
    latest = pd.DataFrame(10.0, hours.index, list(CITIES))
    forecast = latest + 1
    gap, repeated, demand = drift.daily_gaps(forecast, latest, hours)
    assert gap[drift.FRANCE].tolist() == pytest.approx([1.0, 1.0])
    assert demand.iloc[0] == pytest.approx(2.0)
    assert np.isnan(demand.iloc[1])
    assert repeated["Paris"].tolist() == [24, 48]
