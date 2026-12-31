"""Rolling backtest: replay past days as if each forecast had been made on time.

A model is trained on what was known then, used for a few days, and trained again. So every
forecast comes from a model that never saw the day it is judged on.
"""

import os
from concurrent.futures import ProcessPoolExecutor

import pandas as pd
from threadpoolctl import threadpool_limits

from elec_mlops.recipes import DAY, Recipe

# For a whole year. Each process loads pandas and scikit-learn, so more would not help.
WORKERS = min(6, os.cpu_count() or 1)


def backtest(
    recipe: Recipe,
    hours: pd.DataFrame,
    first: pd.Timestamp,
    last: pd.Timestamp,
    retrain: str = "7D",
    workers: int = 1,
) -> pd.DataFrame:
    """Return the hours from `first` to `last` with a `forecast_mw` column.

    `retrain` is how often the model is trained again, as a pandas frequency.
    Each period has its own model, so several processes can share the work.
    """
    starts = pd.date_range(first, last, freq=retrain)
    periods = [
        (recipe, hours, start, end - DAY)
        for start, end in zip(starts, [*starts[1:], last + DAY], strict=True)
    ]
    if workers == 1:
        forecasts = [_period(*period) for period in periods]
    else:
        with ProcessPoolExecutor(workers, initializer=_one_thread) as pool:
            forecasts = list(pool.map(_period, *zip(*periods, strict=True)))
    rows = hours[hours["local_date"].between(first, last)]
    return rows.assign(forecast_mw=pd.concat(forecasts))


def _period(
    recipe: Recipe, hours: pd.DataFrame, first: pd.Timestamp, last: pd.Timestamp
) -> pd.Series:
    """Train once, then forecast each day from `first` to `last`."""
    model = recipe.train(hours, first - 2 * DAY)
    return pd.concat([recipe.forecast(model, hours, day) for day in pd.date_range(first, last)])


def _one_thread() -> None:
    """The processes already use every core."""
    threadpool_limits(1)
