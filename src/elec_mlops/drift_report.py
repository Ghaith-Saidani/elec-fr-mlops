"""Check the newest public data and the live forecasts, and write one small JSON file.

docs/drift-report.md describes the file. The alerts and the status page read it.
"""

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
from elec_fr.api import DataError

from elec_mlops import drift, live
from elec_mlops.faults import Raw, read_raw
from elec_mlops.recipes import DAY, PARIS
from elec_mlops.source import ROOT, fetch_data, fetch_holidays, latest_data_commit
from elec_mlops.train import last_complete_day

FILE = ROOT / "drift.json"
SCHEMA = 1
MAX_AGE = 3  # days: elec-fr-platform normally publishes yesterday every morning
HISTORY = 130  # days read before today


def run(folder: Path, output: Path, now: datetime) -> dict:
    if not folder.exists():
        raise DataError(f"{folder} does not exist: run state-clone first")
    commit = latest_data_commit()
    holidays = fetch_holidays()
    raw = read_raw(fetch_data(commit), holidays)
    errors = live_errors(folder, raw.hours)
    result = {
        "schema": SCHEMA,
        "made_at_utc": f"{now:%Y-%m-%dT%H:%M:%SZ}",
        "data_commit": commit,
        "detectors": build(raw, errors, holidays, now),
    }
    text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")
    return result


def live_errors(folder: Path, hours: pd.DataFrame) -> pd.DataFrame:
    """MAE and bias of the live forecasts, one row per day that is over.

    `build` takes any table of this shape, so another source of live errors can replace it.
    """
    files = sorted((folder / live.FOLDER).glob("*.csv"))
    if not files:
        return pd.DataFrame(columns=["mae", "bias"], index=pd.DatetimeIndex([]), dtype=float)
    stored = pd.concat([pd.read_csv(file) for file in files])
    forecast = pd.Series(
        stored["forecast_mw"].to_numpy(), index=pd.to_datetime(stored["hour_utc"], utc=True)
    )
    return drift.daily_errors(hours.assign(forecast_mw=hours["hour_utc"].map(forecast)))


def build(raw: Raw, errors: pd.DataFrame, holidays: pd.Series, now: datetime) -> dict:
    """State, reason and date of each detector. `errors` has the columns `mae` and `bias`."""
    limits = drift.read_limits()
    today = pd.Timestamp(now).tz_convert(PARIS).tz_localize(None).normalize()
    last = last_complete_day(raw.hours)
    raw = raw.up_to(last)
    recent = raw.hours["local_date"] > last - HISTORY * DAY
    near = Raw(raw.hours[recent], raw.forecast[recent], raw.latest[recent])
    gaps, repeated, demand = drift.daily_gaps(near.forecast, near.latest, near.hours)
    status = drift.daily_status(raw.hours)
    parts = {
        "temperature": drift.temperature_drift(gaps, repeated, limits["temperature"]),
        "demand": drift.demand_drift(demand, limits["demand"], status),
    }
    data = _entry(drift.worst(*parts.values()), today)
    data["parts"] = {name: _entry(table, today) for name, table in parts.items()}

    groups = drift.conditions(raw.with_temperature(), holidays)
    errors = errors.loc[:last]
    limits = limits["performance"]
    if len(errors):
        table = drift.performance_drift(errors, groups, limits["reference"], limits)
        performance = _entry(table, today)
    else:
        text = f"no scored live day yet, minimum {drift.MIN_ERROR_DAYS}"
        performance = {"state": drift.UNKNOWN, "reason": text, "date": None, "since": None}
    performance["scored_days"] = len(errors)

    information = _entry(drift.data_status(status), today)
    information["status"] = str(status.iloc[-1])
    information["since"] = f"{_since(status):%Y-%m-%d}"
    return {"data_drift": data, "performance_drift": performance, "data_status": information}


def _entry(table: pd.DataFrame, today: pd.Timestamp) -> dict:
    """The newest day of a detector. Old data says nothing about today."""
    day = table.index[-1]
    state, reason, since = table.at[day, "state"], table.at[day, "reason"], _since(table["state"])
    if (today - day).days > MAX_AGE:
        state, since = drift.UNKNOWN, day
        reason = f"nothing newer than {day:%Y-%m-%d}"
    return {
        "state": state,
        "reason": reason,
        "date": f"{day:%Y-%m-%d}",
        "since": f"{since:%Y-%m-%d}",
    }


def _since(values: pd.Series) -> pd.Timestamp:
    """First day of the current run of equal values."""
    return values.index[(values != values.shift()).cumsum() == (values != values.shift()).sum()][0]
