"""The raw inputs of the forecast, and faults added to them on purpose.

A fault goes into the raw values, before any feature. What the model makes of it is then replayed.
"""

from dataclasses import dataclass, replace
from pathlib import Path

import pandas as pd
from elec_fr import open_meteo
from elec_fr.api import DataError

from elec_mlops.source import load_hours

LATEST = f"{open_meteo.LATEST}_not_for_training"
CITIES = list(open_meteo.CITIES)


@dataclass(frozen=True)
class Raw:
    """Hours of demand, with two temperatures per city: one row per hour in each table."""

    hours: pd.DataFrame
    forecast: pd.DataFrame  # made two days ahead: an input of the model
    latest: pd.DataFrame  # for monitoring only, because it was not known in time

    def with_temperature(self) -> pd.DataFrame:
        """The hours, with the temperature of France computed from the cities."""
        weights = pd.Series({name: city.weight for name, city in open_meteo.CITIES.items()})
        temperature = (self.forecast[CITIES] * weights).sum(axis=1, skipna=False) / weights.sum()
        return self.hours.assign(temperature_forecast_c=temperature)

    def up_to(self, last: pd.Timestamp) -> "Raw":
        rows = self.hours["local_date"] <= last
        return Raw(self.hours[rows], self.forecast[rows], self.latest[rows])


def read_raw(data: Path, holidays: pd.Series, last: str | None = None) -> Raw:
    """Read the raw city files. Nothing after the day `last` is kept."""
    hours = load_hours(data, holidays)
    files = sorted((data / "open_meteo").glob("*.parquet"))
    if not files:
        raise DataError(f"No weather file in {data}")
    cities = pd.concat([pd.read_parquet(file) for file in files], ignore_index=True)
    forecast, latest = (
        cities.pivot(index="time", columns="city", values=name)
        .reindex(index=hours["hour_utc"], columns=CITIES)
        .set_axis(hours.index)
        for name in (open_meteo.FORECAST, LATEST)
    )
    raw = Raw(hours, forecast, latest)
    return raw if last is None else raw.up_to(pd.Timestamp(last))


@dataclass(frozen=True)
class Fault:
    """`size` is in °C for a temperature and in % for a demand."""

    kind: str
    size: float = 0

    def apply(self, raw: Raw, start: pd.Timestamp, city: str) -> Raw:
        """Add the fault to every hour from the start of the day `start`."""
        after = raw.hours["local_date"] >= start
        match self.kind:
            case "offset":  # only the forecast that feeds the model is wrong
                return replace(raw, forecast=_shift(raw.forecast, after, CITIES, self.size))
            case "offset one city":
                return replace(raw, forecast=_shift(raw.forecast, after, [city], self.size))
            case "offset everywhere":  # both temperatures are wrong: their gap does not move
                return replace(
                    raw,
                    forecast=_shift(raw.forecast, after, CITIES, self.size),
                    latest=_shift(raw.latest, after, CITIES, self.size),
                )
            case "stuck":
                return _stuck(raw, after, CITIES)
            case "stuck one city":
                return _stuck(raw, after, [city])
            case "level":  # RTE's forecast is assumed to stay right
                return replace(raw, hours=_scale(raw.hours, after, self.size))
            case "status":  # from here on the data is real-time, and lower than the final one
                hours = _scale(raw.hours, after, self.size)
                status = hours["data_status"].where(~after, "real_time")
                return replace(raw, hours=hours.assign(data_status=status))
        raise ValueError(f"Unknown fault {self.kind!r}")


def _shift(table: pd.DataFrame, after: pd.Series, cities: list[str], size: float) -> pd.DataFrame:
    table = table.copy()
    table.loc[after, cities] += size
    return table


def _scale(hours: pd.DataFrame, after: pd.Series, percent: float) -> pd.DataFrame:
    demand = hours["demand_mw"]
    return hours.assign(demand_mw=demand.where(~after, demand * (1 + percent / 100)))


def _stuck(raw: Raw, after: pd.Series, cities: list[str]) -> Raw:
    """Every value stays at the one of the first wrong hour."""

    def freeze(table: pd.DataFrame) -> pd.DataFrame:
        table = table.copy()
        table.loc[after, cities] = table.loc[after, cities].iloc[0].to_numpy()
        return table

    return replace(raw, forecast=freeze(raw.forecast), latest=freeze(raw.latest))
