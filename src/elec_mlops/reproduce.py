"""Replay a year with elec_fr on the public files, and compare with the published backtest."""

import pandas as pd
from elec_fr.backtest import backtest, comparable, score

from elec_mlops.source import fetch_data, fetch_holidays, load_hours

# Version of the data behind the scores published by elec-fr-platform.
REFERENCE_DATA_COMMIT = "eaf4f7107221ebbfd809f19a3a2ac05f6dc66bd0"


def reproduce(year: int, commit: str) -> dict[str, float]:
    """Replay the days of `year` that elec-fr-platform published, and compare."""
    data = fetch_data(commit)
    published = pd.read_parquet(data / "dashboard" / "backtest" / f"{year}.parquet")
    days = published["local_time"].dt.normalize()
    replayed = backtest(load_hours(data, fetch_holidays()), days.min(), days.max())
    return compare(replayed, published)


def compare(replayed: pd.DataFrame, published: pd.DataFrame) -> dict[str, float]:
    """Compare two sets of forecasts hour by hour, not only by their average error."""
    ours, theirs = (
        comparable(table).set_index("hour_utc")[["demand_mw", "forecast_mw"]]
        for table in (replayed, published)
    )
    if not ours.index.equals(theirs.index):
        raise ValueError(f"Not the same hours: {len(ours)} replayed, {len(theirs)} published")
    if (ours["demand_mw"] - theirs["demand_mw"]).abs().max() > 0.1:
        raise ValueError("The demand differs: the data changed since the scores were published")
    difference = (ours["forecast_mw"] - theirs["forecast_mw"]).abs()
    scores = score(ours["demand_mw"], ours["forecast_mw"])
    return {
        "hours": scores["hours"],
        "mae_mw": scores["mae_mw"],
        "published_mae_mw": score(theirs["demand_mw"], theirs["forecast_mw"])["mae_mw"],
        "bias_mw": scores["bias_mw"],
        "median_difference_mw": difference.median(),
        "largest_difference_mw": difference.max(),
    }
