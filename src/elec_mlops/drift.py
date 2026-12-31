"""Three detectors: has the data changed, has the model become worse, how final is the data?

They are pure functions on daily tables. Each gives one state a day, with a reason. Limits are in
drift_limits.json, chosen on 2025 alone by `drift_tuning`.

A day is judged once it is over, so the latest temperature forecast may be used here. It must never
become an input of the model.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from elec_fr.open_meteo import CITIES

LIMITS_FILE = Path(__file__).with_name("drift_limits.json")

OK, UNKNOWN, WARNING, ALERT = "ok", "unknown", "warning", "alert"
SEVERITY = {OK: 0, UNKNOWN: 1, WARNING: 2, ALERT: 3}
FRANCE = "France"
DEMAND = "demand"

# Gaps: short windows find large faults at once, long ones find small faults later.
GAP_WINDOWS = (1, 7)
REFERENCE_DAYS = 28  # a gap is compared with its own last weeks
MIN_REFERENCE_DAYS = 14
OLDEST_REFERENCE = 90  # days
MIN_HOURS = 20  # hours a day needs to be judged

# Errors.
ERROR_WINDOWS = (3, 14)
MIN_ERROR_DAYS = 14  # with fewer scored days, the performance is unknown
ERROR_HISTORY = 28  # days in which these scored days must be

KNOWN_STATUS = ("real_time", "consolidated", "final")


def read_limits() -> dict:
    return json.loads(LIMITS_FILE.read_text(encoding="utf-8"))


# Daily tables


def daily_gaps(
    forecast: pd.DataFrame, latest: pd.DataFrame, hours: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
    """Return temperature gaps, the longest repetition, and the demand gap, one row a day.

    `forecast` (two days ahead) and `latest` hold one column per city and one row per row of
    `hours`. The demand is compared with the forecast of RTE, in %, because that forecast already
    follows the season and the weather.
    """
    dates = hours["local_date"].to_numpy()
    gap = forecast - latest
    weights = pd.Series({name: city.weight for name, city in CITIES.items()})
    gap[FRANCE] = (gap[weights.index] * weights).sum(axis=1, skipna=False) / weights.sum()
    demand = 100 * (hours["demand_mw"] / hours["rte_forecast_mw"] - 1)
    return (
        _daily_mean(gap, dates),
        repeated_hours(forecast).groupby(dates).max(),
        _daily_mean(demand.to_frame(DEMAND), dates)[DEMAND],
    )


def _daily_mean(table: pd.DataFrame, dates: np.ndarray) -> pd.DataFrame:
    groups = table.groupby(dates)
    return groups.mean().where(groups.count() >= MIN_HOURS)


def repeated_hours(table: pd.DataFrame) -> pd.DataFrame:
    """For each hour, for how many hours in a row the value has been the same."""
    result = {}
    for name, values in table.items():
        run = (values != values.shift()).cumsum()
        result[name] = (values.groupby(run).cumcount() + 1).where(values.notna(), 0)
    return pd.DataFrame(result, index=table.index)


def daily_errors(hours: pd.DataFrame) -> pd.DataFrame:
    """MAE and bias of each day, from hours with `demand_mw` and `forecast_mw`."""
    error = hours["forecast_mw"] - hours["demand_mw"]
    groups = pd.DataFrame({"mae": error.abs(), "bias": error}).groupby(hours["local_date"])
    return groups.mean().where(groups.count() >= MIN_HOURS).dropna()


def conditions(hours: pd.DataFrame, holidays: pd.Series) -> pd.Series:
    """Group of similar days. A season is mostly its temperature and its holidays."""
    temperature = hours.groupby("local_date")["temperature_forecast_c"].mean()
    days = temperature.index
    group = pd.cut(
        temperature, [-50, 5, 10, 20, 50], right=False, labels=["cold", "cool", "mild", "warm"]
    ).astype(object)
    near = {day + pd.Timedelta(days=shift) for day in holidays for shift in (-1, 0, 1)}
    month_day = days.month * 100 + days.day
    group[days.isin(list(near)) | (month_day >= 1222) | (month_day <= 102)] = "holiday"
    return group


# Detectors


def temperature_drift(
    gaps: pd.DataFrame, repeated: pd.DataFrame, limits: dict, status: pd.Series | None = None
) -> pd.DataFrame:
    """An offset moves the gap between two forecasts. A stuck sensor repeats one value."""
    result = gap_drift(gaps, limits, "°C")
    hours, city = repeated.max(axis=1), repeated.idxmax(axis=1)
    for day in result.index:
        run = int(hours[day])
        if run < limits["repeated_hours_warning"]:
            continue
        state = ALERT if run >= limits["repeated_hours_alert"] else WARNING
        text = f"{city[day]}: the same temperature for {run} hours in a row"
        if SEVERITY[state] > SEVERITY[result.at[day, "state"]]:
            result.loc[day, ["state", "reason"]] = state, text
        elif state == result.at[day, "state"]:
            result.at[day, "reason"] += f"; {text}"
    return result


def demand_drift(gap: pd.Series, limits: dict, status: pd.Series) -> pd.DataFrame:
    """Measured demand against the forecast of RTE. Days of another status are not compared."""
    return gap_drift(gap.to_frame(), limits, "%", status)


def gap_drift(
    gaps: pd.DataFrame, limits: dict, unit: str, status: pd.Series | None = None
) -> pd.DataFrame:
    """Compare the last days of each column with the weeks before.

    Days in alert are kept out of the reference. Otherwise a lasting fault would become normal
    after a few weeks, and the alert would close by itself.
    """
    gaps = gaps.asfreq("D")
    values, count = gaps.to_numpy(), len(gaps)
    kind = np.zeros(count) if status is None else pd.factorize(status.reindex(gaps.index))[0]
    excluded = np.zeros(values.shape, dtype=bool)
    rows, before = [], OK
    for t in range(count):
        found = []  # score, column, window, change
        for column, name in enumerate(gaps.columns):
            for window in GAP_WINDOWS:
                change = _change(values[:, column], excluded[:, column], kind, t, window)
                if change is not None:
                    score = abs(change) / limits["spread"][name][str(window)]
                    found.append((score, column, window, change))
        if len({column for _, column, _, _ in found}) < len(gaps.columns):
            missing = "too few comparable days before, or a day without data"
            # A column that can be judged may still give an alert.
            if not found or max(found)[0] < limits["warning"]:
                rows.append((UNKNOWN, missing, np.nan))
                before = UNKNOWN
                continue
        score, column, window, change = max(found)
        state = _state(score, limits, before)
        if state == ALERT:
            for each, col, days, _ in found:
                if each >= limits["alert"]:
                    excluded[t - days + 1 : t + 1, col] = True
                elif each >= limits["warning"]:
                    excluded[t, col] = True
        # One decimal would hide a small change of the temperature.
        reason = (
            f"{gaps.columns[column]}: gap moved by {change:+.2f} {unit} over {window} "
            f"day{'s' if window > 1 else ''}, {score:.1f} times its usual change"
        )
        rows.append((state, reason, score))
        before = state
    return pd.DataFrame(rows, index=gaps.index, columns=["state", "reason", "score"])


def _change(
    values: np.ndarray, excluded: np.ndarray, kind: np.ndarray, t: int, window: int
) -> float | None:
    """Mean of the last days minus the median of the weeks before. None if it cannot be judged."""
    start = t - window + 1
    if start < 0:
        return None
    recent = slice(start, t + 1)
    if np.isnan(values[recent]).any() or (kind[recent] != kind[t]).any():
        return None
    old = slice(max(0, t - OLDEST_REFERENCE), start)
    usable = ~np.isnan(values[old]) & ~excluded[old] & (kind[old] == kind[t])
    reference = values[old][usable][-REFERENCE_DAYS:]
    if len(reference) < MIN_REFERENCE_DAYS:
        return None
    return float(values[recent].mean() - np.median(reference))


def _state(score: float, limits: dict, before: str) -> str:
    """An alert ends below the warning limit only, so that it does not open and close."""
    if score >= limits["alert"] or (before == ALERT and score >= limits["warning"]):
        return ALERT
    return WARNING if score >= limits["warning"] else OK


def performance_drift(
    errors: pd.DataFrame, groups: pd.Series, reference: dict, limits: dict
) -> pd.DataFrame:
    """Compare MAE and bias with those of the backtest on days of the same group.

    `errors` has one row per scored day, with `mae` and `bias`. A day without a forecast is
    simply absent. Only a higher MAE counts, but a bias counts in both directions.
    """
    days = errors.index
    result = pd.DataFrame(index=days)
    scores = error_scores(errors, groups, reference, limits["spread"])
    before = OK
    rows = []
    for position, day in enumerate(days):
        recent = int(((days > day - pd.Timedelta(days=ERROR_HISTORY)) & (days <= day)).sum())
        if recent < MIN_ERROR_DAYS:
            before = UNKNOWN
            text = f"{recent} scored days in the last {ERROR_HISTORY}, minimum {MIN_ERROR_DAYS}"
            rows.append((UNKNOWN, text, np.nan))
            continue
        name, window = scores.loc[day].idxmax()
        score = float(scores.loc[day].max())
        last = errors.iloc[position - window + 1 : position + 1][name]
        usual = [reference[group][name]["mean"] for group in groups.reindex(last.index)]
        state = _state(score, limits, before)
        reason = (
            f"{name.upper() if name == 'mae' else name} over {window} days: {last.mean():,.0f} MW, "
            f"against {np.mean(usual):,.0f} MW in the backtest on similar days, "
            f"{score:.1f} times the usual change"
        )
        rows.append((state, reason, score))
        before = state
    result[["state", "reason", "score"]] = pd.DataFrame(
        rows, index=days, columns=["state", "reason", "score"]
    )
    return result


def error_scores(
    errors: pd.DataFrame, groups: pd.Series, reference: dict, spread: dict | None = None
) -> pd.DataFrame:
    """Error of the last days above that of similar days, one column per measure and window."""
    group = groups.reindex(errors.index)
    result = {}
    for name in ("mae", "bias"):
        mean, deviation = (
            group.map({key: values[name][part] for key, values in reference.items()}).astype(float)
            for part in ("mean", "deviation")
        )
        for window in ERROR_WINDOWS:
            above = (errors[name] - mean).rolling(window).sum()
            score = above / (deviation**2).rolling(window).sum() ** 0.5
            if spread is not None:
                score = score / spread[name][str(window)]
            result[name, window] = score.abs() if name == "bias" else score
    return pd.DataFrame(result)


def error_reference(errors: pd.DataFrame, groups: pd.Series) -> dict:
    """Mean and spread of the daily errors in each group, from a backtest."""
    parts = errors.groupby(groups.reindex(errors.index))
    return {
        str(name): {"days": len(part)}
        | {
            column: {
                "mean": round(float(part[column].mean()), 1),
                "deviation": round(float(part[column].std()), 1),
            }
            for column in ("mae", "bias")
        }
        for name, part in parts
    }


def data_status(status: pd.Series) -> pd.DataFrame:
    """Which version of the demand is each day? Information only: never a warning or an alert."""
    status = status.sort_index()
    since = status.index.to_series().groupby((status != status.shift()).cumsum()).transform("min")
    previous = status.groupby((status != status.shift()).cumsum()).first().shift()
    before = (status != status.shift()).cumsum().map(previous)
    rows = []
    for day, value in status.items():
        if value not in KNOWN_STATUS:
            rows.append((UNKNOWN, f"unknown status {value!r}"))
            continue
        text = f"{value} since {since[day]:%Y-%m-%d}"
        rows.append((OK, text if pd.isna(before[day]) else f"{text}, {before[day]} before"))
    return pd.DataFrame(rows, index=status.index, columns=["state", "reason"])


def daily_status(hours: pd.DataFrame) -> pd.Series:
    """Least reliable status of each day that has a demand. An unknown name comes first."""
    known = hours[hours["demand_mw"].notna()]
    names = ("other", *KNOWN_STATUS)
    order = {name: rank for rank, name in enumerate(names)}
    rank = known["data_status"].map(order).fillna(0).groupby(known["local_date"]).min()
    return rank.map(dict(enumerate(names)))


def worst(*parts: pd.DataFrame) -> pd.DataFrame:
    """Join several states of the same day: the most serious one, with its reasons."""
    days = parts[0].index
    rows = []
    for day in days:
        each = [part.loc[day] for part in parts if day in part.index]
        top = max(each, key=lambda row: SEVERITY[row["state"]])["state"]
        rows.append((top, "; ".join(row["reason"] for row in each if row["state"] == top)))
    return pd.DataFrame(rows, index=days, columns=["state", "reason"])
