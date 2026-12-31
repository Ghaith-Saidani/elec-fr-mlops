"""What a recipe is, and the recipes that are trained every week.

A recipe says how to make a model: its cutoff, its features, and the model itself. A version is
one trained model made with a recipe. docs/adding-a-recipe.md explains how to add one.

On day D we forecast every hour of day D+1. The cutoff is an hour of day D, in Paris. A recipe
only receives what was known at its cutoff, both in the backtest and in the live job.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd
from elec_fr.api import DataError
from elec_fr.features import build_features
from elec_fr.model import BoostedTrees, HourlyRidge, Model

PARIS = "Europe/Paris"
DAY = pd.Timedelta(days=1)
HOUR = pd.Timedelta(hours=1)

# All that a recipe may read. The forecast of RTE is left out: nobody knows when it appears.
INPUTS = [
    "hour_utc",
    "local_time",
    "local_date",
    "local_hour",
    "local_month",
    "is_holiday",
    "demand_mw",
    "temperature_forecast_c",
]


def cutoff_utc(day: pd.Timestamp, cutoff_hour: int) -> pd.Timestamp:
    """The cutoff for the forecast of `day`: an hour in Paris on the day before."""
    return (day - DAY + cutoff_hour * HOUR).tz_localize(PARIS).tz_convert("UTC")


def known_at(hours: pd.DataFrame, day: pd.Timestamp, cutoff_hour: int) -> pd.DataFrame:
    """What was known at the cutoff for the forecast of `day`. Later demand is removed.

    The temperature is a forecast made two days ahead, so it is known up to the end of `day`.
    """
    rows = hours.loc[hours["local_date"] <= day, INPUTS]
    finished = rows["hour_utc"] + HOUR <= cutoff_utc(day, cutoff_hour)
    return rows.assign(demand_mw=rows["demand_mw"].where(finished))


@dataclass(frozen=True)
class Recipe:
    name: str  # identifies the recipe for ever: change it when the features or the model change
    cutoff_hour: int  # hour of day D in Paris: 0 for midnight, 12 for noon
    history_days: int  # days before the target day that its features need
    build_features: Callable[[pd.DataFrame], pd.DataFrame]  # same index as the hours it receives
    make_model: Callable[[], Model]
    trusted: tuple[str, ...]  # classes that the stored model may contain

    def inputs(self, hours: pd.DataFrame, day: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Hours known for the forecast of `day` that have every feature, and these features."""
        known = known_at(hours, day, self.cutoff_hour)
        features = self.build_features(known)
        complete = features.notna().all(axis=1)
        return known[complete], features[complete]

    def train(self, hours: pd.DataFrame, last_training_day: pd.Timestamp) -> Model:
        """Train on the days up to `last_training_day`."""
        # The first day such a model can forecast is two days later: D-1 is its last full day.
        known, features = self.inputs(hours, last_training_day + 2 * DAY)
        rows = known["demand_mw"].notna() & (known["local_date"] <= last_training_day)
        known, features = known[rows], features[rows]
        return self.make_model().fit(features, known["local_hour"], known["demand_mw"])

    def forecast(self, model: Model, hours: pd.DataFrame, day: pd.Timestamp) -> pd.Series:
        """Forecast each hour of `day`. An hour with a missing input stays empty."""
        recent = hours[hours["local_date"] >= day - self.history_days * DAY]
        known, features = self.inputs(recent, day)
        target = known["local_date"] == day
        result = pd.Series(float("nan"), index=hours.index[hours["local_date"] == day])
        if target.any():
            result[known.index[target]] = model.predict(
                features[target], known.loc[target, "local_hour"]
            )
        return result


# The oldest input is the demand 14 days before, or 15 when an hour is missing.
HISTORY_DAYS = 15
RIDGE = Recipe(
    "ridge-v1", 0, HISTORY_DAYS, build_features, HourlyRidge, ("elec_fr.model.HourlyRidge",)
)
TREES = Recipe(
    "trees-v1",
    0,
    HISTORY_DAYS,
    build_features,
    BoostedTrees,
    (
        "elec_fr.model.BoostedTrees",
        "sklearn.ensemble._hist_gradient_boosting.predictor.TreePredictor",
    ),
)
RECIPES = {recipe.name: recipe for recipe in (RIDGE, TREES)}


def get_recipe(name: str) -> Recipe:
    if name not in RECIPES:
        raise DataError(f"Unknown recipe {name!r}: choose one of {', '.join(RECIPES)}")
    return RECIPES[name]
