import pandas as pd
import pytest
from elec_fr.api import DataError
from toys import CHEATING_NOON, RIDGE, TOY_NOON

from elec_mlops.recipes import INPUTS, cutoff_utc, get_recipe, known_at


@pytest.mark.parametrize(
    "day, hour, expected",
    [
        ("2025-01-10", 0, "2025-01-08 23:00"),
        ("2025-01-10", 12, "2025-01-09 11:00"),
        ("2025-07-10", 12, "2025-07-09 10:00"),
        # The clocks change on 30 March at 02:00: noon that day is already summer time.
        ("2025-03-31", 12, "2025-03-30 10:00"),
    ],
)
def test_the_cutoff_is_an_hour_in_paris_on_the_day_before(day, hour, expected):
    assert cutoff_utc(pd.Timestamp(day), hour) == pd.Timestamp(expected, tz="UTC")


@pytest.mark.parametrize(
    "cutoff_hour, last_known", [(0, "2025-03-18 23:00"), (12, "2025-03-19 11:00")]
)
def test_only_hours_finished_at_the_cutoff_are_known(history, cutoff_hour, last_known):
    known = known_at(history, pd.Timestamp("2025-03-20"), cutoff_hour)
    measured = known[known["demand_mw"].notna()]
    assert measured["local_time"].max() == pd.Timestamp(last_known)
    # The weather of the target day is a forecast made two days ahead. Later days are not known.
    assert known["local_time"].max() == pd.Timestamp("2025-03-20 23:00")
    assert known["temperature_forecast_c"].notna().all()


def test_a_recipe_never_sees_the_forecast_of_rte(history):
    # We do not know when RTE publishes it, so it could come from after the cutoff.
    known = known_at(history, pd.Timestamp("2025-03-20"), 0)
    assert list(known) == INPUTS
    assert not {"rte_forecast_mw", "baseline_mw"} & set(INPUTS)


def test_a_recipe_that_looks_after_its_cutoff_gets_nothing(history):
    day = pd.Timestamp("2025-03-20")
    model = TOY_NOON.train(history, pd.Timestamp("2025-03-15"))
    assert TOY_NOON.forecast(model, history, day).notna().all()
    assert CHEATING_NOON.forecast(model, history, day).isna().all()


def test_an_hour_with_a_missing_input_has_no_forecast(history):
    model = RIDGE.train(history, pd.Timestamp("2025-03-15"))
    row = history.index[history["local_time"] == "2025-03-20 08:00"][0]
    history.loc[history["local_date"] == "2025-03-13", "demand_mw"] = None
    forecast = RIDGE.forecast(model, history, pd.Timestamp("2025-03-20"))
    assert forecast.isna()[row]


def test_refuses_an_unknown_recipe():
    with pytest.raises(DataError, match="ridge-v1"):
        get_recipe("nothing-v1")
