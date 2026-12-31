import elec_fr.backtest
import pandas as pd
import pytest
from toys import RIDGE, TOY_NOON

from elec_mlops.backtest import backtest
from elec_mlops.recipes import RECIPES

FIRST, LAST = pd.Timestamp("2025-03-10"), pd.Timestamp("2025-03-29")


@pytest.mark.parametrize(
    "recipe, retrain", [(RIDGE, "D"), (RIDGE, "7D"), (RECIPES["trees-v1"], "7D")]
)
def test_gives_the_same_forecasts_as_elec_fr(history, recipe, retrain):
    ours = backtest(recipe, history, FIRST, LAST, retrain)
    theirs = elec_fr.backtest.backtest(history, FIRST, LAST, retrain, recipe.make_model)
    assert ours["forecast_mw"].notna().sum() == 20 * 24
    pd.testing.assert_series_equal(ours["forecast_mw"], theirs["forecast_mw"], rtol=1e-12)


def test_several_processes_change_nothing(history):
    alone = backtest(RIDGE, history, FIRST, LAST)
    pd.testing.assert_frame_equal(backtest(RIDGE, history, FIRST, LAST, workers=2), alone)


@pytest.mark.parametrize("recipe", [RIDGE, TOY_NOON], ids=lambda r: r.name)
def test_nothing_after_the_cutoff_of_the_last_day_is_used(history, recipe):
    before = backtest(recipe, history, FIRST, LAST)["forecast_mw"]
    from_hour = pd.Timestamp("2025-03-28") + pd.Timedelta(hours=recipe.cutoff_hour)
    history.loc[history["local_time"] >= from_hour, "demand_mw"] = -1e6
    pd.testing.assert_series_equal(
        backtest(recipe, history, FIRST, LAST)["forecast_mw"], before, check_exact=True
    )


def test_every_model_is_older_than_the_days_it_is_judged_on(history, monkeypatch):
    seen = []
    train = type(RIDGE).train

    def spy(recipe, hours, last_day):
        seen.append(last_day)
        return train(recipe, hours, last_day)

    monkeypatch.setattr(type(RIDGE), "train", spy)
    backtest(RIDGE, history, FIRST, LAST, "7D")
    # Two days before the first day of each week, as in the weekly job.
    assert seen == list(pd.to_datetime(["2025-03-08", "2025-03-15", "2025-03-22"]))
