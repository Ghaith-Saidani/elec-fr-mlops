"""The daily job: forecast tomorrow with the champion, and store it for good.

These are the only live forecasts of the project. A stored day is never written again, and a
missed day stays missing: there is no way to ask for another day than tomorrow.

The hours come from the files that elec-fr-platform publishes in the morning. The same values are
read from the original sources, to check the files and to fill the hours they do not have yet.
"""

from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests
from elec_fr import eco2mix, open_meteo
from elec_fr.api import DataError
from elec_fr.forecast import PLAUSIBLE_MW
from elec_fr.months import month_range, tomorrow_in_paris

from elec_mlops import state, train
from elec_mlops.champion import checked_champion
from elec_mlops.recipes import DAY, HOUR, PARIS, cutoff_utc, known_at
from elec_mlops.source import add_calendar, fetch_holidays, latest_data_commit

FOLDER = "live"
CONTEXT = timedelta(days=16)  # the features look back two weeks
SAME = 0.06  # the published files are rounded to 0.1
MAX_DIFFERENT = 0.05  # share of the hours that may differ, because RTE revises some
STATUS = {
    "Données temps réel": "real_time",
    "Données consolidées": "consolidated",
    "Données définitives": "final",
}


def run(folder: Path, now: datetime) -> bool:
    """Forecast tomorrow and store it. Return False if that day was already stored."""
    day = pd.Timestamp(tomorrow_in_paris(now))
    file = folder / FOLDER / f"{day:%Y-%m}.csv"
    if file.exists() and f"{day:%Y-%m-%d}" in set(pd.read_csv(file)["local_time"].str[:10]):
        return False

    client = state.client(folder)
    version = checked_champion(client, folder)
    recipe = train.recipe_of(client.get_run(version.run_id))
    cutoff = cutoff_utc(day, recipe.cutoff_hour)
    if now < cutoff:
        raise DataError(f"The cutoff of {recipe.name} is {cutoff}: run this job later")

    commit = latest_data_commit()
    hours, facts = gather(train.load(commit), try_api(day, now), day, recipe.cutoff_hour)
    if hours.loc[hours["hour_utc"] == cutoff - HOUR, "demand_mw"].isna().any():
        raise DataError(f"No demand yet at {cutoff - HOUR}, the last hour before the cutoff")
    forecast = recipe.forecast(train.load_model(folder, version), hours, day)
    if forecast.isna().any():
        raise DataError(f"{forecast.isna().sum()} hours of {day:%Y-%m-%d} have a missing input")
    if not forecast.between(*PLAUSIBLE_MW).all():
        raise DataError(f"Forecast out of range: {forecast.min():.0f} to {forecast.max():.0f} MW")

    rows = hours.loc[forecast.index]
    table = pd.DataFrame(
        {
            "hour_utc": rows["hour_utc"],
            "local_time": rows["local_time"],
            "forecast_mw": forecast.round(1),
            # As visible now. Often empty, because RTE publishes it later. Never an input.
            "rte_forecast_mw": rows["rte_forecast_mw"].round().astype("Int64"),
            "model_version": int(version.version),
            "recipe": recipe.name,
            "cutoff_utc": cutoff,
            "made_at_utc": pd.Timestamp(now).floor("s"),
            "data_commit": commit,
        }
        | facts
    )
    text = table.to_csv(
        index=False,
        header=not file.exists(),
        date_format="%Y-%m-%dT%H:%M:%S",
        lineterminator="\n",
    )
    file.parent.mkdir(exist_ok=True)
    with file.open("a", encoding="utf-8", newline="\n") as output:
        output.write(text)
    return True


def read(folder: Path) -> pd.DataFrame:
    """Every stored forecast, one row per hour. Empty before the first live day."""
    files = sorted((folder / FOLDER).glob("*.csv"))
    if not files:
        columns = ["hour_utc", "local_time", "forecast_mw", "model_version", "made_at_utc"]
        table = pd.DataFrame(columns=columns)
    else:
        table = pd.concat([pd.read_csv(file) for file in files], ignore_index=True)
    return table.assign(
        hour_utc=pd.to_datetime(table["hour_utc"], utc=True),
        local_time=pd.to_datetime(table["local_time"]),
    )


def gather(
    published: pd.DataFrame, api: pd.DataFrame | None, day: pd.Timestamp, cutoff_hour: int
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Every hour up to the end of `day`: the published value, or the one of the API.

    Also return how many hours needed the API, how many were compared, and how many differ.
    """
    end = (day + DAY).tz_localize(PARIS).tz_convert("UTC")
    index = pd.date_range(published["hour_utc"].min(), end, freq="h", inclusive="left")
    names = ["data_status", "demand_mw", "rte_forecast_mw", "temperature_forecast_c"]
    files = published.set_index("hour_utc")[names].reindex(index)
    other = files.iloc[:0] if api is None else api.set_index("hour_utc")[names]
    other = other.reindex(index)

    # RTE replaces real-time data by consolidated data, which is higher. That is no error.
    same_status = files["data_status"] == other["data_status"]
    demand_gap = (files["demand_mw"] - other["demand_mw"]).abs()[same_status].reindex(index)
    weather_gap = (files["temperature_forecast_c"] - other["temperature_forecast_c"]).abs()
    checked = int((demand_gap.notna() | weather_gap.notna()).sum())
    different = int(((demand_gap > SAME) | (weather_gap > SAME)).sum())
    if different > MAX_DIFFERENT * checked:
        raise DataError(f"{different} of {checked} hours differ between the files and the API")

    hours = files.where(files.notna(), other).rename_axis("hour_utc").reset_index()
    hours["local_time"] = hours["hour_utc"].dt.tz_convert(PARIS).dt.tz_localize(None)
    hours = add_calendar(hours, fetch_holidays())
    known = known_at(hours, day, cutoff_hour)
    filled = [
        known[name].notna() & files[name].isna().to_numpy()
        for name in ("demand_mw", "temperature_forecast_c")
    ]
    return hours, {
        "api_hours": int((filled[0] | filled[1]).sum()),
        "checked_hours": checked,
        "different_hours": different,
    }


def try_api(day: pd.Timestamp, now: datetime) -> pd.DataFrame | None:
    """The published files are often enough, so an API that is down must not cost a day."""
    try:
        return read_api(day.date(), now)
    except (DataError, requests.RequestException) as error:
        print(f"The files could not be checked: {error}")
        return None


def read_api(day: date, now: datetime) -> pd.DataFrame:
    """Recent demand from éco2mix and temperature from Open-Meteo, hour by hour."""
    demand_months, weather_months = months_needed(day, now)
    demand = pd.concat([eco2mix.fetch_month(m, now).to_pandas() for m in demand_months])
    weather = pd.concat([open_meteo.fetch_month(m, now).to_pandas() for m in weather_months])
    temperature = hourly_temperature(weather).rename("temperature_forecast_c")
    return (
        hourly_demand(demand).join(temperature, how="outer").rename_axis("hour_utc").reset_index()
    )


def months_needed(day: date, now: datetime) -> tuple[list[date], list[date]]:
    """Months of demand, up to now, and of weather, up to the day to forecast."""
    first = day - CONTEXT
    return month_range(first, now.date()), month_range(first, day)


def hourly_demand(quarters: pd.DataFrame) -> pd.DataFrame:
    """Average of :00 and :30, as in elec-fr-platform. An hour with a missing half is empty."""
    halves = quarters[quarters["date_heure"].dt.minute.isin([0, 30])]
    halves = halves.assign(status=halves["nature"].map(STATUS))
    groups = halves.groupby(halves["date_heure"].dt.floor("h"))
    columns = {"demand_mw": "consommation", "rte_forecast_mw": "prevision_j1"}
    result = {
        name: groups[source].mean().where(groups[source].count() == 2)
        for name, source in columns.items()
    }
    # 'real_time' comes last in the alphabet: the least reliable half gives the status.
    return pd.DataFrame(result | {"data_status": groups["status"].max()})


def hourly_temperature(cities: pd.DataFrame) -> pd.Series:
    """Average of the cities, weighted by population. Empty if one city is missing."""
    table = cities.pivot(index="time", columns="city", values=open_meteo.FORECAST)
    weights = pd.Series({name: city.weight for name, city in open_meteo.CITIES.items()})
    return (table[weights.index] * weights).sum(axis=1, skipna=False) / weights.sum()
