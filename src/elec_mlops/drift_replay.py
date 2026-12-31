"""Choose the limits of the drift detectors on 2025, and measure the detectors on a year.

Order matters: the limits are chosen on 2025 and committed, and only then is 2026 replayed, once.
"""

import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import cache

import numpy as np
import pandas as pd
from scipy.stats import beta, chi2
from threadpoolctl import threadpool_limits

from elec_mlops import drift
from elec_mlops.backtest import WORKERS
from elec_mlops.chain import Chain
from elec_mlops.faults import CITIES, Fault, Raw, read_raw
from elec_mlops.recipes import DAY, RIDGE
from elec_mlops.source import fetch_data, fetch_holidays
from elec_mlops.train import last_complete_day

TUNING_YEAR = 2025
HORIZON = 28  # days: a fault that is not found by then is missed
HISTORY = 130  # days read before a fault, for the references of the detectors
STEP = 10  # days between two trials, so that they start on every day of the week
QUICK_STEP = 60
MONTH = 365.25 / 12

# What was accepted when the limits were chosen, on the clean data of 2025, for each part.
MAX_ALERTS = 3  # a year
MAX_WARNINGS = 12  # a year
GRID = np.round(np.arange(1.0, 8.01, 0.1), 1)

PARTS = ("temperature", "demand", "performance")
FAULTS = [
    *(Fault("offset", sign * size) for size in (1, 2, 4) for sign in (1, -1)),
    *(Fault("offset one city", sign * size) for size in (2, 4) for sign in (1, -1)),
    *(Fault("offset everywhere", sign * size) for size in (2, 4) for sign in (1, -1)),
    Fault("stuck"),
    Fault("stuck one city"),
    *(Fault("level", sign * size) for size in (2, 5, 10) for sign in (1, -1)),
]
# RTE's real-time data is lower than what replaces it. By how much is an assumption here.
STATUS_CHANGES = [Fault("status", 0), Fault("status", -1), Fault("status", -2)]


@dataclass
class World:
    """Clean data and clean replay of one year, kept in each process."""

    raw: Raw
    chain: Chain
    errors: pd.DataFrame
    groups: pd.Series
    holidays: pd.Series
    refused: int


def world(data_commit: str, year: int) -> World:
    holidays = fetch_holidays()
    raw = read_raw(fetch_data(data_commit), holidays, f"{year}-12-31")
    last = last_complete_day(raw.hours)
    raw = raw.up_to(last)
    hours = raw.with_temperature()
    chain = Chain(RIDGE, hours)
    # A few weeks more, so that the performance is known from the first day of the year.
    replay, refused = chain.run(pd.Timestamp(f"{year}-01-01") - HORIZON * DAY, last)
    errors = drift.daily_errors(replay)
    return World(raw, chain, errors, drift.conditions(hours, holidays), holidays, refused)


def states(
    raw: Raw, errors: pd.DataFrame, groups: pd.Series, limits: dict
) -> dict[str, pd.DataFrame]:
    """Every part of the detectors, one row a day."""
    gaps, repeated, demand = drift.daily_gaps(raw.forecast, raw.latest, raw.hours)
    status = drift.daily_status(raw.hours)
    return {
        "temperature": drift.temperature_drift(gaps, repeated, limits["temperature"]),
        "demand": drift.demand_drift(demand, limits["demand"], status),
        "performance": drift.performance_drift(
            errors, groups, limits["performance"]["reference"], limits["performance"]
        ),
    }


# Choosing the limits


def tune(data_commit: str) -> dict:
    """Limits from the clean data of 2025. Nothing of 2026 is read."""
    clean = world(data_commit, TUNING_YEAR)
    year = slice(f"{TUNING_YEAR}-01-01", f"{TUNING_YEAR}-12-31")
    clean.errors = clean.errors.loc[year]
    # Older days cannot change the states of the year.
    before = pd.Timestamp(f"{TUNING_YEAR}-01-01") - HISTORY * DAY
    gaps, repeated, demand = (
        table.loc[before:]
        for table in drift.daily_gaps(clean.raw.forecast, clean.raw.latest, clean.raw.hours)
    )
    status = drift.daily_status(clean.raw.hours)

    longest = int(repeated.loc[year].max().max())
    temperature = {
        "spread": _gap_spread(gaps, year),
        # A whole day of one value is always found: the limit stays well below 24 hours.
        "repeated_hours_warning": longest + 2,
        "repeated_hours_alert": max(longest + 4, 12),
    }
    demand_limits = {"spread": _gap_spread(demand.to_frame(), year, status)}
    reference = drift.error_reference(clean.errors, clean.groups)
    performance = {
        "spread": _error_spread(clean.errors, clean.groups),
        "reference": reference,
    }

    def temperature_states(limits):
        return drift.gap_drift(gaps, limits, "°C")["state"].loc[year]

    def demand_states(limits):
        return drift.demand_drift(demand, limits, status)["state"].loc[year]

    _choose(temperature, temperature_states)
    _choose(demand_limits, demand_states)
    _choose(performance, lambda limits: _error_states(clean, limits))
    return {
        "tuned_on": str(TUNING_YEAR),
        "data_commit": data_commit,
        "rule": f"on clean {TUNING_YEAR}, each part gives at most {MAX_ALERTS} alerts "
        f"and {MAX_WARNINGS} warnings",
        "temperature": temperature,
        "demand": demand_limits,
        "performance": performance,
    }


def _gap_spread(gaps: pd.DataFrame, year: slice, status: pd.Series | None = None) -> dict:
    """Standard deviation, over the year, of the change that the detector looks at."""
    gaps = gaps.asfreq("D")
    kind = np.zeros(len(gaps)) if status is None else pd.factorize(status.reindex(gaps.index))[0]
    result = {}
    for name in gaps.columns:
        values = gaps[name].to_numpy()
        none = np.zeros(len(values), dtype=bool)
        result[name] = {}
        for window in drift.GAP_WINDOWS:
            changes = pd.Series(
                [drift._change(values, none, kind, t, window) for t in range(len(values))],
                index=gaps.index,
                dtype=float,
            )
            # Around zero, not around the mean: a usual shift must not count as a fault.
            result[name][str(window)] = round(float((changes.loc[year] ** 2).mean() ** 0.5), 3)
    return result


def _other_months(clean: World) -> pd.DataFrame:
    """Scores of each month against the other months of the year, never against itself."""
    parts = []
    month = clean.errors.index.month
    for number in range(1, 13):
        reference = drift.error_reference(clean.errors[month != number], clean.groups)
        scores = drift.error_scores(clean.errors, clean.groups, reference)
        parts.append(scores[month == number])
    return pd.concat(parts)


def _error_spread(errors: pd.DataFrame, groups: pd.Series) -> dict:
    fake = World(None, None, errors, groups, None, 0)
    scores = _other_months(fake)
    return {
        name: {
            str(window): round(float((scores[name, window] ** 2).mean() ** 0.5), 3)
            for window in drift.ERROR_WINDOWS
        }
        for name in ("mae", "bias")
    }


def _error_states(clean: World, limits: dict) -> pd.Series:
    scores = _other_months(clean)
    for name, window in scores.columns:
        scores[name, window] /= limits["spread"][name][str(window)]
    result, before = [], drift.OK
    for position, score in enumerate(scores.max(axis=1)):
        before = (
            drift.UNKNOWN
            if position + 1 < drift.MIN_ERROR_DAYS
            else drift._state(score, limits, before)
        )
        result.append(before)
    return pd.Series(result, index=scores.index)


def _choose(limits: dict, states_of) -> None:
    """Lowest limits that stay within the accepted number of false alarms.

    The search goes down from the highest limit and stops at the first one that gives too many.
    Going up would choose a limit so low that the alert never ends, which counts as one alert.
    """

    def alerts(warning: float, alert: float) -> int:
        limited = limits | {"warning": float(warning), "alert": float(alert)}
        return len(episodes(states_of(limited)))

    def lowest(values: np.ndarray, accepted) -> float:
        chosen = None
        for value in sorted(values, reverse=True):
            if not accepted(value):
                break
            chosen = float(value)
        if chosen is None:
            raise ValueError("Even the highest limit gives too many alerts")
        return chosen

    # A warning is counted like an alert with a lower limit.
    alert = lowest(GRID, lambda value: alerts(value, value) <= MAX_ALERTS)
    warning = lowest(GRID[alert >= GRID], lambda value: alerts(value, value) <= MAX_WARNINGS)
    # An alert lasts until the score is below the warning limit, which can only join alerts.
    limits |= {"alert": alert, "warning": warning}


def episodes(states: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """First and last day of each alert. Every new alert counts, even one day after another."""
    alert = states == drift.ALERT
    number = (alert != alert.shift(fill_value=False)).cumsum()[alert]
    return [(days.index[0], days.index[-1]) for _, days in number.groupby(number)]


# Measuring


_WORLD: World | None = None
_LIMITS: dict | None = None


def _prepare(data_commit: str, year: int, limits: dict) -> None:
    global _WORLD, _LIMITS
    threadpool_limits(1)
    _WORLD, _LIMITS = world(data_commit, year), limits


@cache
def _without_fault(start: pd.Timestamp) -> tuple[Raw, pd.DataFrame, dict[str, pd.DataFrame]]:
    """The days around a trial, and their states. The same for every fault of that date."""
    clean, first, end = _WORLD, start - HISTORY * DAY, start + (HORIZON - 1) * DAY
    rows = clean.raw.hours["local_date"].between(first, end)
    raw = Raw(clean.raw.hours[rows], clean.raw.forecast[rows], clean.raw.latest[rows])
    errors = clean.errors.loc[first:end]
    return raw, errors, states(raw, errors, clean.groups, _LIMITS)


def _trial(task: tuple[Fault, pd.Timestamp, str]) -> dict:
    """Replay one fault, and compare the alerts with those of the same days without it."""
    fault, start, city = task
    clean, end = _WORLD, start + (HORIZON - 1) * DAY
    raw, before, usual = _without_fault(start)
    wrong = fault.apply(raw, start, city)
    # The model needs the whole history, the detectors only the last months.
    whole = fault.apply(clean.raw, start, city).up_to(end)
    replay, refused = Chain(RIDGE, whole.with_temperature(), clean.chain).run(start, end)
    errors = pd.concat([before.loc[: start - DAY], drift.daily_errors(replay)])
    # The wrong temperature also changes the group of the day, as it would in real life.
    groups = drift.conditions(wrong.with_temperature(), clean.holidays)
    results = states(wrong, errors, groups, _LIMITS)
    found = {"fault": fault.kind, "size": fault.size, "start": start, "refused": refused}
    for part in PARTS:
        alert, normal = (
            each[part]["state"].reindex(pd.date_range(start, end)) == drift.ALERT
            for each in (results, usual)
        )
        new = alert & ~normal
        found[part] = (new.idxmax() - start).days + 1 if new.any() else np.inf
    found["data"] = min(found["temperature"], found["demand"])
    found["any"] = min(found["data"], found["performance"])
    return found


def starts(year: int, last: pd.Timestamp, step: int) -> pd.DatetimeIndex:
    return pd.date_range(f"{year}-01-10", last - (HORIZON - 1) * DAY, freq=f"{step}D")


def evaluate(data_commit: str, year: int, quick: bool = False) -> dict:
    """Replay `year` without a fault, then with every fault at many dates."""
    limits = drift.read_limits()
    clean = world(data_commit, year)
    last = clean.errors.index.max()
    errors = clean.errors.loc[f"{year}-01-01" :]
    results = states(clean.raw, clean.errors, clean.groups, limits)
    results = {
        name: table.loc[f"{year}-01-01" : f"{year}-12-31"] for name, table in results.items()
    }
    results["data"] = drift.worst(results["temperature"], results["demand"])
    results["any"] = drift.worst(results["data"], results["performance"])

    dates = starts(year, last, QUICK_STEP if quick else STEP)
    tasks = [
        (fault, start, CITIES[number % len(CITIES)])
        for fault in [*FAULTS, *STATUS_CHANGES]
        for number, start in enumerate(dates)
    ]
    with ProcessPoolExecutor(
        WORKERS, initializer=_prepare, initargs=(data_commit, year, limits)
    ) as pool:
        trials = pd.DataFrame(pool.map(_trial, tasks, chunksize=4))
    return {
        "year": year,
        "days": len(errors),
        "first": errors.index.min(),
        "last": last,
        "mae_mw": errors["mae"].mean(),
        "refused": clean.refused,
        "states": results,
        "status": drift.data_status(drift.daily_status(clean.raw.hours)).loc[f"{year}-01-01" :],
        "trials": trials,
        "starts": len(dates),
        "periods": len(dates) if quick else max(1, len(dates) * STEP // HORIZON),
    }


def rate_range(count: int, months: float) -> tuple[float, float]:
    """95% range of a monthly rate (exact Poisson range)."""
    low = chi2.ppf(0.025, 2 * count) / 2 if count else 0.0
    return low / months, chi2.ppf(0.975, 2 * count + 2) / 2 / months


def share_range(count: int, trials: int, periods: int) -> tuple[float, float]:
    """95% range of a share, as if there were only `periods` independent trials.

    Trials that overlap see the same weather, so counting all of them would look too certain.
    """
    hits = count / trials * periods
    low = beta.ppf(0.025, hits, periods - hits + 1) if hits else 0.0
    high = beta.ppf(0.975, hits + 1, periods - hits) if hits < periods else 1.0
    return float(low), float(high)


def summary(result: dict) -> str:
    """The results as Markdown tables."""
    months = result["days"] / MONTH
    lines = [
        f"REPLAY of {result['year']}, not live results: {result['days']} days, "
        f"{result['first']:%Y-%m-%d} to {result['last']:%Y-%m-%d}. "
        f"MAE without faults {result['mae_mw']:.0f} MW, {result['refused']} refreshes refused.",
        "",
        "### Clean data",
        "",
        "| Detector | Alerts | A month | 95% range | Days in alert | Warning days | Unknown days |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, table in result["states"].items():
        found = episodes(table["state"])
        low, high = rate_range(len(found), months)
        counts = table["state"].value_counts()
        lines.append(
            f"| {name} | {len(found)} | {len(found) / months:.2f} | {low:.2f} to {high:.2f} | "
            f"{counts.get(drift.ALERT, 0)} | {counts.get(drift.WARNING, 0)} | "
            f"{counts.get(drift.UNKNOWN, 0)} |"
        )
    lines += ["", "| Alert | From | To | First reason |", "|---|---|---|---|"]
    for name in PARTS:
        table = result["states"][name]
        for first, last in episodes(table["state"]):
            reason = table.at[first, "reason"]
            lines.append(f"| {name} | {first:%Y-%m-%d} | {last:%Y-%m-%d} | {reason} |")

    trials, periods = result["trials"], result["periods"]
    lines += [
        "",
        f"### Injected faults: {result['starts']} start dates, {HORIZON} days each, "
        f"counted as {periods} independent periods",
        "",
        "| Fault | Size | Trials | Missed | 95% range | Median delay | Worst delay | "
        "Missed by data | Missed by performance | Refreshes refused |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    faults = trials[trials["fault"] != "status"]
    for (kind, size), rows in faults.groupby([faults["fault"], faults["size"].abs()], sort=False):
        missed = int(np.isinf(rows["any"]).sum())
        low, high = share_range(missed, len(rows), periods)
        found = rows.loc[~np.isinf(rows["any"]), "any"]
        lines.append(
            f"| {kind} | {_size(kind, size)} | {len(rows)} | {missed} ({missed / len(rows):.0%}) | "
            f"{low:.0%} to {high:.0%} | {_delay(rows['any'].median())} | "
            f"{_delay(np.inf if missed else found.max())} | "
            f"{np.isinf(rows['data']).mean():.0%} | {np.isinf(rows['performance']).mean():.0%} | "
            f"{int(rows['refused'].sum())} |"
        )
    lines += [
        "",
        "### Simulated change of status (not a fault: an alert is a false alarm)",
        "",
        "| Demand becomes real-time and | Trials | Demand alerts | Performance alerts |",
        "|---|---|---|---|",
    ]
    status = trials[trials["fault"] == "status"]
    for size, rows in status.groupby("size", sort=False):
        text = "does not change" if size == 0 else f"{-size:g}% lower"
        lines.append(
            f"| {text} | {len(rows)} | {np.isfinite(rows['demand']).sum()} | "
            f"{np.isfinite(rows['performance']).sum()} |"
        )
    lines += ["", "### Data status", ""]
    lines += [f"- {text}" for text in result["status"]["reason"].unique()]
    return "\n".join(lines)


def _size(kind: str, size: float) -> str:
    if kind.startswith("stuck"):
        return ""
    return f"±{size:g}{'%' if kind == 'level' else ' °C'}"


def _delay(days: float) -> str:
    return f"over {HORIZON} days" if np.isinf(days) else f"{days:g} d"


def write_limits(limits: dict) -> None:
    text = json.dumps(limits, indent=2, ensure_ascii=False) + "\n"
    drift.LIMITS_FILE.write_text(text, encoding="utf-8", newline="\n")
