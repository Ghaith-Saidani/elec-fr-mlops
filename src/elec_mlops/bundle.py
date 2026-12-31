"""The champion in a small folder: all that the service reads. MLflow is not needed to load it.

    manifest.json  version, recipe, cutoff, commits, packages, and the sha256 of the other files
    model.skops    the trained model
    holidays.csv   French public holidays
    check.json     one real request and its forecast, made again at each start of the service

The sha256 finds a damaged or swapped file. It is not a signature: whoever can write the files can
also write the manifest.
"""

import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import skops.io
from elec_fr.api import DataError
from elec_fr.model import Model

from elec_mlops.recipes import DAY, HOUR, Recipe, cutoff_utc, get_recipe

MANIFEST = "manifest.json"
MODEL, HOLIDAYS, CHECK = FILES = ("model.skops", "holidays.csv", "check.json")
# Same as in train.py, which cannot be imported here because it loads MLflow. A test compares them.
SAME_MW = 1e-6


@dataclass(frozen=True)
class Champion:
    manifest: dict
    recipe: Recipe
    model: Model
    holidays: pd.Series
    check: dict


def write(
    folder: Path, recipe: Recipe, facts: dict, model: bytes, holidays: bytes, check: dict
) -> dict:
    """Write a new bundle and return its manifest."""
    contents = dict(zip(FILES, (model, holidays, _json(check)), strict=True))
    manifest = facts | {
        "recipe": recipe.name,
        "cutoff_hour": recipe.cutoff_hour,
        "history_days": recipe.history_days,
        "files": {name: _sha256(content) for name, content in contents.items()},
    }
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        raise DataError(f"{folder} already exists") from None
    for name, content in contents.items():
        (folder / name).write_bytes(content)
    # Last, so that an unfinished bundle has no manifest and is refused.
    (folder / MANIFEST).write_bytes(_json(manifest))
    return manifest


def load(folder: Path) -> Champion:
    """Read a bundle. Nothing is used before its sha256 is verified."""
    try:
        manifest = json.loads(_read(folder, MANIFEST))
        expected = {name: manifest["files"][name] for name in FILES}
        recipe = get_recipe(manifest["recipe"])
        declared = {name: manifest[name] for name in ("cutoff_hour", "history_days")}
        manifest["model_version"], manifest["last_training_day"], manifest["data_commit"]
    except (ValueError, KeyError, TypeError) as error:
        raise DataError(f"{MANIFEST} cannot be used: {error!r}") from error
    for name, value in declared.items():
        if value != getattr(recipe, name):
            raise DataError(
                f"{recipe.name} has {name} {getattr(recipe, name)} here, but {value} in the bundle"
            )
    contents = {}
    for name in FILES:
        contents[name] = _read(folder, name)
        if _sha256(contents[name]) != expected[name]:
            raise DataError(f"{name} does not have the sha256 of the manifest")
    try:
        model = skops.io.loads(contents[MODEL], trusted=list(recipe.trusted))
    except Exception as error:  # skops has no common class for its errors
        raise DataError(f"{MODEL} cannot be loaded with the trusted classes: {error}") from error
    holidays = pd.read_csv(io.BytesIO(contents[HOLIDAYS]), parse_dates=["holiday_date"])
    return Champion(manifest, recipe, model, holidays["holiday_date"], json.loads(contents[CHECK]))


def request_for(recipe: Recipe, hours: pd.DataFrame, day: pd.Timestamp) -> dict:
    """The request that asks the service for `day`, with what was known at the cutoff."""
    first = day - recipe.history_days * DAY
    rows = hours[hours["local_date"].between(first, day)]
    known = rows["hour_utc"] + HOUR <= cutoff_utc(day, recipe.cutoff_hour)
    return {
        "target_date": f"{day:%Y-%m-%d}",
        "hours": [
            {
                "hour_utc": f"{time:%Y-%m-%dT%H:%M:%SZ}",
                "demand_mw": None if pd.isna(demand) else float(demand),
                "temperature_forecast_c": None if pd.isna(temperature) else float(temperature),
            }
            for time, demand, temperature in zip(
                rows["hour_utc"],
                rows["demand_mw"].where(known),
                rows["temperature_forecast_c"],
                strict=True,
            )
        ],
    }


def example(recipe: Recipe, model: Model, hours: pd.DataFrame, day: pd.Timestamp) -> dict:
    """A request and the forecast of this model for it."""
    return {
        "request": request_for(recipe, hours, day),
        "forecast_mw": recipe.forecast(model, hours, day).tolist(),
    }


def _read(folder: Path, name: str) -> bytes:
    try:
        return (folder / name).read_bytes()
    except OSError as error:
        raise DataError(f"{name} cannot be read: {type(error).__name__}") from error


def _json(value: dict) -> bytes:
    return (json.dumps(value, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
