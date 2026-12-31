"""Rolling backtest: replay past days as if each forecast had been made on time.

A model is trained on what was known then, used for a few days, and trained again. So every
forecast comes from a model that never saw the day it is judged on.
"""

import pandas as pd

from elec_mlops.recipes import DAY, Recipe


def backtest(
    recipe: Recipe,
    hours: pd.DataFrame,
    first: pd.Timestamp,
    last: pd.Timestamp,
    retrain: str = "7D",
) -> pd.DataFrame:
    """Return the hours from `first` to `last` with a `forecast_mw` column.

    `retrain` is how often the model is trained again, as a pandas frequency.
    """
    starts = pd.date_range(first, last, freq=retrain)
    forecasts = []
    for start, end in zip(starts, [*starts[1:], last + DAY], strict=True):
        model = recipe.train(hours, start - 2 * DAY)
        for day in pd.date_range(start, end - DAY):
            forecasts.append(recipe.forecast(model, hours, day))
    rows = hours[hours["local_date"].between(first, last)]
    return rows.assign(forecast_mw=pd.concat(forecasts))
