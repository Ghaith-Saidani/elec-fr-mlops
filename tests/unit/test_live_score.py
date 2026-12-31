import pandas as pd
import pytest

from elec_mlops import live_score


def tables(first="2027-01-01", hours=48, error=100.0, rte_error=-300.0, status="real_time"):
    """Live forecasts with a constant error, and the measured demand."""
    local = pd.date_range(first, periods=hours, freq="h", tz="Europe/Paris")
    utc = local.tz_convert("UTC")
    forecasts = pd.DataFrame({"hour_utc": utc, "forecast_mw": 50_000 + error})
    measured = pd.DataFrame(
        {
            "hour_utc": utc,
            "demand_mw": 50_000.0,
            "rte_forecast_mw": 50_000 + rte_error,
            "data_status": status,
        }
    )
    return forecasts, measured


def test_mae_and_bias_of_a_day():
    forecasts, measured = tables(hours=24, error=0)
    forecasts["forecast_mw"] += [300, -100] * 12
    day = live_score.by_day(live_score.scored_hours(forecasts, measured)).loc["2027-01-01"]
    assert day["hours"] == 24
    assert day["mae"] == 200
    assert day["bias"] == 100  # forecast minus demand: positive means too high


def test_an_hour_without_demand_is_not_scored_and_never_counts_as_zero():
    forecasts, measured = tables(hours=24)
    measured.loc[10:, "demand_mw"] = None
    day = live_score.by_day(live_score.scored_hours(forecasts, measured)).loc["2027-01-01"]
    assert (day["hours"], day["mae"], day["bias"]) == (10, 100, 100)


def test_an_hour_missing_from_the_measured_table_is_not_scored():
    forecasts, measured = tables(hours=48)
    days = live_score.by_day(live_score.scored_hours(forecasts, measured.iloc[:24]))
    assert list(days.index) == [pd.Timestamp("2027-01-01")]


def test_rte_is_compared_on_the_same_hours():
    forecasts, measured = tables(hours=24)
    forecasts.loc[12:, "forecast_mw"] += 1_000  # our bad hours are those without RTE
    measured.loc[12:, "rte_forecast_mw"] = None
    day = live_score.by_day(live_score.scored_hours(forecasts, measured)).loc["2027-01-01"]
    assert day["mae"] == 600
    assert day["rte_hours"] == 12
    assert (day["rte_mae"], day["rte_bias"]) == (300, -300)
    assert (day["mae_same_hours"], day["bias_same_hours"]) == (100, 100)


def test_without_rte_its_scores_are_missing_not_zero():
    forecasts, measured = tables(hours=24)
    measured["rte_forecast_mw"] = None
    day = live_score.by_day(live_score.scored_hours(forecasts, measured)).loc["2027-01-01"]
    assert day["rte_hours"] == 0
    assert pd.isna(day["rte_mae"]) and pd.isna(day["mae_same_hours"])


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["real_time"] * 24, "real_time"),
        (["consolidated"] * 24, "consolidated"),
        (["consolidated"] * 12 + ["real_time"] * 12, "mixed"),
    ],
)
def test_the_status_of_the_demand_is_stated(values, expected):
    forecasts, measured = tables(hours=24)
    measured["data_status"] = values
    scored = live_score.scored_hours(forecasts, measured)
    assert live_score.by_day(scored)["data_status"].item() == expected
    assert live_score.rolling(scored, 7)["data_status"].item() == expected


@pytest.mark.parametrize(("day", "hours"), [("2027-03-28", 23), ("2027-10-31", 25)])
def test_days_are_days_in_paris_when_the_clock_changes(day, hours):
    forecasts, measured = tables(first=day, hours=hours)
    days = live_score.by_day(live_score.scored_hours(forecasts, measured))
    assert list(days.index) == [pd.Timestamp(day)]
    assert days["hours"].item() == hours


def test_a_window_weighs_every_hour_the_same():
    forecasts, measured = tables(hours=48)
    forecasts.loc[24:, "forecast_mw"] += 200
    measured.loc[36:, "demand_mw"] = None  # 24 hours at 100 MW, 12 hours at 300 MW
    window = live_score.rolling(live_score.scored_hours(forecasts, measured), 7).iloc[-1]
    assert (window["days"], window["hours"]) == (2, 36)
    assert window["mae"] == pytest.approx((24 * 100 + 12 * 300) / 36)


def test_a_window_counts_calendar_days_so_a_missing_day_is_not_replaced_by_an_older_one():
    forecasts, measured = tables(hours=24 * 5)
    forecasts = forecasts.drop(range(48, 72))  # 3 January was missed
    windows = live_score.rolling(live_score.scored_hours(forecasts, measured), 2)
    assert windows["days"].to_dict() == {
        pd.Timestamp("2027-01-01"): 1,
        pd.Timestamp("2027-01-02"): 2,
        pd.Timestamp("2027-01-04"): 1,
        pd.Timestamp("2027-01-05"): 2,
    }


def test_no_known_demand_yet_gives_empty_tables_with_the_same_columns():
    forecasts, measured = tables()
    scored = live_score.scored_hours(forecasts, measured.assign(demand_mw=None))
    full = live_score.scored_hours(forecasts, measured)
    assert live_score.by_day(scored).empty
    assert live_score.rolling(scored, 7).empty
    assert list(live_score.by_day(scored)) == list(live_score.by_day(full))
    assert list(live_score.rolling(scored, 7)) == list(live_score.rolling(full, 7))


def test_the_same_hour_twice_is_refused():
    forecasts, measured = tables(hours=24)
    with pytest.raises(pd.errors.MergeError):
        live_score.scored_hours(pd.concat([forecasts, forecasts]), measured)
