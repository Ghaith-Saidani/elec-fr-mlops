"""MAE and bias of the live forecasts, once the demand is known.

Only tables in, only tables out: no file and no network. The drift report, the status page and the
monitoring all use these functions, so they always show the same numbers.

An error is forecast minus demand, in MW, so a positive bias means that the forecast is too high.
An hour without a measured demand is not scored. It never counts as zero.

The demand of a past hour can change: RTE replaces `real_time` data by `consolidated` data, which
is about 1 GW higher. The same forecast then gets another score, so every score has the status of
the demand it was computed with.
"""

import pandas as pd

PARIS = "Europe/Paris"
MIXED = "mixed"  # the hours do not all have the same status


def scored_hours(forecasts: pd.DataFrame, measured: pd.DataFrame) -> pd.DataFrame:
    """One row per live hour whose demand is known.

    `forecasts` has `hour_utc` and `forecast_mw`. `measured` has `hour_utc`, `demand_mw`,
    `rte_forecast_mw` and `data_status`: RTE's forecast is read there, because it is often not
    published yet when ours is stored.
    """
    hours = forecasts[["hour_utc", "forecast_mw"]].merge(
        measured[["hour_utc", "demand_mw", "rte_forecast_mw", "data_status"]],
        on="hour_utc",
        validate="one_to_one",
    )
    demand = hours["demand_mw"].astype(float)
    error = hours["forecast_mw"].astype(float) - demand
    rte_error = hours["rte_forecast_mw"].astype(float) - demand
    result = pd.DataFrame(
        {
            "day": hours["hour_utc"].dt.tz_convert(PARIS).dt.tz_localize(None).dt.normalize(),
            "error": error,
            "rte_error": rte_error,
            "same_hours_error": error.where(rte_error.notna()),
            "data_status": hours["data_status"],
        }
    )
    return result[error.notna()].sort_values("day", ignore_index=True)


def by_day(scored: pd.DataFrame) -> pd.DataFrame:
    """Scores of each day in Paris that has at least one scored hour. Check `hours`: 23 to 25 is
    a complete day.

    `mae_same_hours` and `bias_same_hours` are ours on the hours that RTE also forecast: compare
    those two with `rte_mae` and `rte_bias`, never `mae`.
    """
    days = scored["day"].unique()
    return _table({day: scored[scored["day"] == day] for day in days}).drop(columns="days")


def rolling(scored: pd.DataFrame, days: int) -> pd.DataFrame:
    """The same scores over the last `days` calendar days, one row per scored day.

    Every hour has the same weight. A day without a score leaves the window smaller: `days` says
    how many were scored.
    """
    length = pd.Timedelta(days=days)
    ends = scored["day"].unique()
    return _table(
        {end: scored[(scored["day"] > end - length) & (scored["day"] <= end)] for end in ends}
    )


def _table(groups: dict[pd.Timestamp, pd.DataFrame]) -> pd.DataFrame:
    rows = [_scores(hours) for hours in groups.values()]
    columns = [
        *("days", "hours", "mae", "bias"),
        *("rte_hours", "rte_mae", "rte_bias", "mae_same_hours", "bias_same_hours"),
        "data_status",
    ]
    return pd.DataFrame(rows, columns=columns, index=pd.DatetimeIndex(list(groups), name="day"))


def _scores(hours: pd.DataFrame) -> dict:
    ours, rte, same = hours["error"], hours["rte_error"], hours["same_hours_error"]
    statuses = hours["data_status"].unique()
    return {
        "days": hours["day"].nunique(),
        "hours": len(hours),
        "mae": ours.abs().mean(),
        "bias": ours.mean(),
        "rte_hours": int(rte.count()),
        "rte_mae": rte.abs().mean(),
        "rte_bias": rte.mean(),
        "mae_same_hours": same.abs().mean(),
        "bias_same_hours": same.mean(),
        "data_status": statuses[0] if len(statuses) == 1 else MIXED,
    }
