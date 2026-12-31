"""Replay the weekly and daily jobs on raw data that may be wrong.

Every Monday a model is trained up to Sunday, and the refresh rules accept or refuse it. The
forecast of Tuesday is the first one it makes. So a fault reaches the features first, then the
training data, exactly as it would in the real jobs.

The features are computed once for all days, which is only right for a midnight cutoff. The tests
compare the result with `backtest`, which cuts the data before each forecast.
"""

import pandas as pd
from elec_fr.api import DataError

from elec_mlops.champion import REFRESH_DAYS
from elec_mlops.promotion import Refresh, judge_refresh
from elec_mlops.recipes import DAY, INPUTS, Recipe

WEEK = 7 * DAY


class Chain:
    """Models and forecasts of one version of the raw data."""

    def __init__(self, recipe: Recipe, hours: pd.DataFrame, clean: "Chain | None" = None) -> None:
        """`clean` is the chain without the fault: `hours` may differ from its start only."""
        if recipe.cutoff_hour != 0:
            raise DataError("This replay needs a recipe with a midnight cutoff")
        self.recipe, self.hours, self.clean = recipe, hours, clean
        self.models, self.change = {}, pd.Timestamp.min
        if clean is None:
            self.features = recipe.build_features(hours[INPUTS])
            return
        columns = ["demand_mw", "temperature_forecast_c"]
        old = clean.hours.loc[hours.index, columns]
        same = (hours[columns] == old) | (hours[columns].isna() & old.isna())
        changed = hours.loc[~same.all(axis=1), "local_date"]
        self.change = changed.min() if len(changed) else pd.Timestamp.max
        # Only the days after the first difference need new features.
        recent = hours[hours["local_date"] >= self.change - recipe.history_days * DAY]
        self.features = clean.features.loc[hours.index].copy()
        if len(changed):
            new = recipe.build_features(recent[INPUTS])
            new = new[recent["local_date"] >= self.change]
            self.features.loc[new.index] = new

    def model(self, last_training_day: pd.Timestamp):
        if self.clean is not None and last_training_day < self.change:
            return self.clean.model(last_training_day)
        if last_training_day not in self.models:
            rows = (
                (self.hours["local_date"] <= last_training_day)
                & self.features.notna().all(axis=1)
                & self.hours["demand_mw"].notna()
            )
            self.models[last_training_day] = self.recipe.make_model().fit(
                self.features[rows],
                self.hours.loc[rows, "local_hour"],
                self.hours.loc[rows, "demand_mw"],
            )
        return self.models[last_training_day]

    def forecast(self, model, first: pd.Timestamp, last: pd.Timestamp) -> pd.Series:
        rows = self.hours["local_date"].between(first, last)
        features, hour = self.features[rows], self.hours.loc[rows, "local_hour"]
        result = pd.Series(float("nan"), index=features.index)
        complete = features.notna().all(axis=1)
        result[complete] = model.predict(features[complete], hour[complete])
        return result

    def accepts(self, sunday: pd.Timestamp, champion: pd.Timestamp) -> bool:
        """Do the refresh rules accept the model of `sunday`, when the champion is older?"""
        first = sunday - (REFRESH_DAYS - 1) * DAY
        # One model for all 28 days, against a new one every week: neither saw the days it judges.
        frozen = self.forecast(self.model(first - 2 * DAY), first, sunday)
        weekly = pd.concat(
            [
                self.forecast(self.model(day - 2 * DAY), day, day + WEEK - DAY)
                for day in pd.date_range(first, sunday, freq="7D")
            ]
        )
        demand = self.hours.loc[frozen.index, "demand_mw"]
        change = self.forecast(self.model(sunday), first, sunday) - self.forecast(
            self.model(champion), first, sunday
        )
        return judge_refresh(
            Refresh(
                champion_last_day=f"{champion:%Y-%m-%d}",
                new_last_day=f"{sunday:%Y-%m-%d}",
                champion_training_hours=0,  # the newer model always has more days here
                new_training_hours=0,
                change_mw=float(change.abs().mean()),
                frozen_mae_mw=float((frozen - demand).abs().mean()),
                weekly_mae_mw=float((weekly - demand).abs().mean()),
            )
        ).accepted

    def run(self, first: pd.Timestamp, last: pd.Timestamp) -> tuple[pd.DataFrame, int]:
        """Forecast every day from `first` to `last`. Also return how many weeks were refused."""
        # The newest Sunday whose model could already forecast `first`.
        sunday = first - 2 * DAY
        sunday -= ((sunday.day_of_week + 1) % 7) * DAY
        champion, day, refused, parts = sunday, first, 0, []
        while day <= last:
            end = min(sunday + WEEK + DAY, last)  # Monday still uses the model of last week
            parts.append(self.forecast(self.model(champion), day, end))
            day, sunday = end + DAY, sunday + WEEK
            if day <= last:
                if self.accepts(sunday, champion):
                    champion = sunday
                else:
                    refused += 1
        forecast = pd.concat(parts)
        return self.hours.loc[forecast.index].assign(forecast_mw=forecast), refused
