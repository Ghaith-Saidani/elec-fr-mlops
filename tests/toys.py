"""Small recipes that exist only to test the interface. None of them is a real model."""

from dataclasses import replace

import numpy as np
import pandas as pd

from elec_mlops.recipes import RECIPES, Recipe

RIDGE = RECIPES["ridge-v1"]


def morning_mean(hours: pd.DataFrame, last_hour: int = 11) -> pd.DataFrame:
    """Average demand of the morning before the target day, up to `last_hour` included."""
    morning = hours[hours["local_hour"] <= last_hour]
    mean = morning.groupby("local_date")["demand_mw"].agg(lambda day: day.mean(skipna=False))
    before = hours["local_date"] - pd.Timedelta(days=1)
    return pd.DataFrame({"morning": before.map(mean)}, index=hours.index)


class SameAsMorning:
    """Forecasts the morning average for every hour. It learns nothing."""

    def fit(self, features, local_hour, demand):
        return self

    def predict(self, features, local_hour) -> np.ndarray:
        return features["morning"].to_numpy()


TOY_NOON = Recipe("toy-noon", 12, 1, morning_mean, SameAsMorning, ("toys.SameAsMorning",))
# Reads the hour from 12:00 to 13:00, which is after its cutoff.
CHEATING_NOON = replace(
    TOY_NOON, name="cheating-noon", build_features=lambda hours: morning_mean(hours, 12)
)
