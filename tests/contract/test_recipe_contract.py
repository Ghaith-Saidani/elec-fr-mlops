"""What every recipe must respect. A new recipe in RECIPES is tested here without more code."""

import re

import pandas as pd
import pytest
import skops.io
from conftest import small_history
from toys import CHEATING_NOON, RIDGE, TOY_NOON

from elec_mlops.recipes import INPUTS, RECIPES, cutoff_utc

LAST_TRAINING_DAY = pd.Timestamp("2025-03-15")
# An ordinary day, the day of the clock change, and the days that look back on it.
DAYS = pd.to_datetime(["2025-03-20", "2025-03-30", "2025-03-31", "2025-04-01"])
HOUR = pd.Timedelta(hours=1)

every_recipe = pytest.mark.parametrize(
    "recipe", [*RECIPES.values(), TOY_NOON], ids=lambda r: r.name
)


@pytest.fixture(scope="module")
def hours():
    return small_history(days=100, not_measured_from="2025-04-05")


@pytest.fixture(scope="module")
def models(hours):
    recipes = [*RECIPES.values(), TOY_NOON]
    return {recipe.name: recipe.train(hours, LAST_TRAINING_DAY) for recipe in recipes}


def features_of(recipe, hours, day):
    """Features straight from the recipe, without the protection of `known_at`."""
    return recipe.build_features(hours[INPUTS])[hours["local_date"] == day]


def with_absurd_future(hours, recipe, day):
    after = hours["hour_utc"] + HOUR > cutoff_utc(day, recipe.cutoff_hour)
    changed = hours.copy()
    changed.loc[after, "demand_mw"] = -1e6
    return changed


def assert_ignores_the_future(recipe, hours, day):
    changed = with_absurd_future(hours, recipe, day)
    pd.testing.assert_frame_equal(
        features_of(recipe, hours, day), features_of(recipe, changed, day)
    )


@every_recipe
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_changing_everything_after_the_cutoff_changes_nothing(recipe, hours, models, day):
    assert_ignores_the_future(recipe, hours, day)
    changed = with_absurd_future(hours, recipe, day)
    model = models[recipe.name]
    pd.testing.assert_series_equal(
        recipe.forecast(model, hours, day), recipe.forecast(model, changed, day)
    )


def test_the_leakage_test_can_fail(hours):
    with pytest.raises(AssertionError):
        assert_ignores_the_future(CHEATING_NOON, hours, DAYS[0])


@every_recipe
def test_the_last_hour_before_the_cutoff_is_used(recipe, hours, models):
    # Otherwise the declared cutoff is too late, and the live job waits for nothing.
    day = DAYS[0]
    last = hours["hour_utc"] + HOUR == cutoff_utc(day, recipe.cutoff_hour)
    assert last.sum() == 1
    changed = hours.copy()
    changed.loc[last, "demand_mw"] += 10_000
    assert not features_of(recipe, hours, day).equals(features_of(recipe, changed, day))


@every_recipe
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_gives_one_number_for_each_hour_of_the_day(recipe, hours, models, day):
    before = hours.copy()
    forecast = recipe.forecast(models[recipe.name], hours, day)
    assert forecast.index.equals(hours.index[hours["local_date"] == day])
    assert forecast.notna().all()
    pd.testing.assert_frame_equal(hours, before)


@every_recipe
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_declared_history_is_enough(recipe, hours, day):
    # The backtest, the live job and later the API only give this many days.
    recent = hours[hours["local_date"] >= day - pd.Timedelta(days=recipe.history_days)]
    pd.testing.assert_frame_equal(
        features_of(recipe, hours, day), features_of(recipe, recent, day), check_exact=True
    )


@every_recipe
def test_training_twice_gives_the_same_forecast(recipe, hours, models):
    again = recipe.train(hours, LAST_TRAINING_DAY)
    pd.testing.assert_series_equal(
        recipe.forecast(models[recipe.name], hours, DAYS[0]),
        recipe.forecast(again, hours, DAYS[0]),
        check_exact=True,
    )


@every_recipe
def test_training_ignores_the_days_after_the_last_one(recipe, hours, models):
    changed = hours.copy()
    changed.loc[changed["local_date"] > LAST_TRAINING_DAY, "demand_mw"] = -1e6
    again = recipe.train(changed, LAST_TRAINING_DAY)
    pd.testing.assert_series_equal(
        recipe.forecast(models[recipe.name], hours, DAYS[0]),
        recipe.forecast(again, hours, DAYS[0]),
        check_exact=True,
    )


@every_recipe
def test_the_model_can_be_stored_with_only_the_declared_classes(recipe, hours, models):
    content = skops.io.dumps(models[recipe.name])
    assert set(skops.io.get_untrusted_types(data=content)) <= set(recipe.trusted)
    stored = skops.io.loads(content, trusted=list(recipe.trusted))
    pd.testing.assert_series_equal(
        recipe.forecast(models[recipe.name], hours, DAYS[0]),
        recipe.forecast(stored, hours, DAYS[0]),
        check_exact=True,
    )


@every_recipe
def test_the_name_is_simple_and_the_cutoff_is_an_hour(recipe):
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", recipe.name)
    assert recipe.cutoff_hour in range(24)


def test_recipes_are_listed_under_their_own_name():
    assert all(name == recipe.name for name, recipe in RECIPES.items())
    assert RIDGE.cutoff_hour == 0
