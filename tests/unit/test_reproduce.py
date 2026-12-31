import pandas as pd
import pytest

from elec_mlops.reproduce import compare


def table(forecast, demand=50_000.0):
    times = pd.date_range("2026-01-01", periods=len(forecast), freq="h", tz="UTC")
    return pd.DataFrame(
        {
            "hour_utc": times,
            "demand_mw": demand,
            "forecast_mw": forecast,
            "baseline_mw": 1.0,
            "rte_forecast_mw": 1.0,
            "rte_corrected_mw": 1.0,
        }
    )


def test_reports_both_errors_and_the_largest_hourly_difference():
    result = compare(table([50_100.0, 49_900.0]), table([50_110.0, 49_900.0]))
    assert result["hours"] == 2
    assert result["mae_mw"] == pytest.approx(100)
    assert result["published_mae_mw"] == pytest.approx(105)
    assert result["largest_difference_mw"] == pytest.approx(10)


def test_opposite_hourly_errors_cannot_hide_behind_the_same_mae():
    result = compare(table([50_100.0]), table([49_900.0]))
    assert result["mae_mw"] == result["published_mae_mw"]
    assert result["largest_difference_mw"] == pytest.approx(200)


def test_refuses_different_hours():
    # Fewer hours could give a better score for the wrong reason.
    with pytest.raises(ValueError, match="same hours"):
        compare(table([50_000.0]), table([50_000.0, 50_000.0]))


def test_refuses_demand_that_changed():
    with pytest.raises(ValueError, match="demand"):
        compare(table([50_000.0]), table([50_000.0], demand=50_001.0))
