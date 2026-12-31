"""Train a model on an exact version of the data, record it in MLflow, and train it again.

The training itself is the one of elec_fr. This module only records what went in and what came
out. It never promotes a model: that is the work of phase 2.
"""

import platform
import zipfile
from importlib.metadata import version as installed
from pathlib import Path

import numpy as np
import pandas as pd
import skops.io
from elec_fr.api import DataError
from elec_fr.backtest import backtest, comparable, score, train_and_predict
from elec_fr.features import build_features
from elec_fr.model import HourlyRidge
from mlflow.entities.model_registry import ModelVersion
from mlflow.exceptions import MlflowException

from elec_mlops import state
from elec_mlops.source import (
    REPOSITORY,
    fetch_data,
    fetch_holidays,
    load_hours,
    repo_commit,
    upstream_commit,
)

EXPERIMENT = "weekly-training"
MODEL = "elec-fr-demand"
CHAMPION = "champion"
REPLAY_DAYS = 28
DAY = pd.Timedelta(days=1)

# The packages that can change a forecast.
PACKAGES = ("numpy", "pandas", "scikit-learn", "scipy", "skops")
# The only class that a model file may contain besides the usual ones of numpy and scikit-learn.
TRUSTED = ["elec_fr.model.HourlyRidge"]


def load(data_commit: str) -> pd.DataFrame:
    return load_hours(fetch_data(data_commit), fetch_holidays())


def last_complete_day(hours: pd.DataFrame) -> pd.Timestamp:
    """Last day whose demand is measured up to 23:00."""
    days = hours.groupby("local_date").agg(
        measured=("demand_mw", lambda demand: demand.notna().all()), end=("local_hour", "max")
    )
    return days.index[days["measured"] & (days["end"] == 23)].max()


def fit(hours: pd.DataFrame, last_training_day: pd.Timestamp) -> tuple[HourlyRidge, pd.Series]:
    """Train up to `last_training_day`. Return the model and its forecast of every hour.

    Most of these hours were used for training: the forecasts serve to compare two models hour by
    hour, never to measure an error.
    """
    features = build_features(hours)
    complete = features.notna().all(axis=1)
    model = HourlyRidge()
    # elec_fr does not return its model, so it is given one to fill.
    forecast = train_and_predict(hours, features, complete, last_training_day, lambda: model)
    return model, pd.Series(forecast, index=hours.index[complete])


def forecast_like(model: HourlyRidge, hours: pd.DataFrame, rows: pd.Index) -> pd.Series:
    features = build_features(hours).loc[rows]
    return pd.Series(model.predict(features, hours.loc[rows, "local_hour"]), index=rows)


def replay_metrics(hours: pd.DataFrame, last_training_day: pd.Timestamp) -> dict[str, float]:
    """Error of this recipe, trained weekly, on the last 28 days. A replay, not live results.

    The new model saw these days, so they cannot judge it. Older models, each trained only on what
    was known at the time, are judged instead.
    """
    known = hours[hours["local_date"] <= last_training_day]
    first = last_training_day - (REPLAY_DAYS - 1) * DAY
    rows = comparable(backtest(known, first, last_training_day, retrain="7D"))
    ours = score(rows["demand_mw"], rows["forecast_mw"])
    rte = score(rows["demand_mw"], rows["rte_forecast_mw"])
    values = {
        "hours": ours["hours"],
        "mae_mw": ours["mae_mw"],
        "bias_mw": ours["bias_mw"],
        "rte_mae_mw": rte["mae_mw"],
    }
    return {f"replay_{REPLAY_DAYS}d_{name}": float(value) for name, value in values.items()}


def environment() -> dict[str, str]:
    return {f"package.{name}": installed(name) for name in PACKAGES}


def train(
    data_commit: str, last_training_day: str, folder: Path = state.FOLDER
) -> tuple[int, dict[str, float]]:
    """Train a model, record the run, and register a version. Return its number and metrics."""
    code = repo_commit()
    hours = load(data_commit)
    day = pd.Timestamp(last_training_day)
    if day > last_complete_day(hours):
        raise DataError(f"The demand is only complete up to {last_complete_day(hours):%Y-%m-%d}")

    model, forecast = fit(hours, day)
    metrics = replay_metrics(hours, day)
    content = skops.io.dumps(model, compression=zipfile.ZIP_DEFLATED)
    stored = forecast_like(skops.io.loads(content, trusted=TRUSTED), hours, forecast.index)
    if not stored.equals(forecast):
        raise DataError("The saved model does not forecast like the trained one")

    # Everything that can fail easily is done: only now is something written.
    client = state.client(folder)
    experiment = client.get_experiment_by_name(EXPERIMENT)
    experiment_id = (
        experiment.experiment_id
        if experiment
        # Without an address, MLflow would write the current folder of this computer.
        else client.create_experiment(EXPERIMENT, f"{state.ARTIFACTS}{EXPERIMENT}")
    )
    run = client.create_run(
        experiment_id,
        run_name=f"until-{day:%Y-%m-%d}",
        tags={
            "elec_fr_commit": upstream_commit(),
            "repo_commit": code,
            "python": platform.python_version(),
            "system": platform.system(),
            "metrics": "replay of past days, not live results",
        }
        | environment(),
    )
    parameters = {
        "model": type(model).__name__,
        "data_commit": data_commit,
        "last_training_day": f"{day:%Y-%m-%d}",
        "training_hours": sum(int(m[0].n_samples_seen_) for m in model.models.values()),
    }
    for name, value in parameters.items():
        client.log_param(run.info.run_id, name, value)
    for name, value in metrics.items():
        client.log_metric(run.info.run_id, name, value)
    source = f"{run.info.artifact_uri}/model.skops"
    file = state.artifact(folder, source)
    file.parent.mkdir(parents=True)
    file.write_bytes(content)
    client.set_terminated(run.info.run_id)
    return register(client, source, run.info.run_id), metrics


def register(client, source: str, run_id: str) -> int:
    """Register a version. Only the very first one becomes champion, because none exists yet."""
    try:
        client.get_registered_model(MODEL)
    except MlflowException:
        client.create_registered_model(MODEL)
    number = int(client.create_model_version(MODEL, source, run_id).version)
    if number == 1:
        client.set_registered_model_alias(MODEL, CHAMPION, "1")
        client.set_model_version_tag(MODEL, "1", "champion_reason", "bootstrap: first version")
    return number


def load_model(folder: Path, version: ModelVersion) -> HourlyRidge:
    """Read a stored model. Unlike pickle, skops refuses any class outside its list."""
    return skops.io.load(state.artifact(folder, version.source), trusted=TRUSTED)


def retrain(number: int, folder: Path = state.FOLDER) -> dict[str, float]:
    """Train a version again from what its run recorded, and compare with the stored model."""
    client = state.client(folder)
    version = client.get_model_version(MODEL, str(number))
    run = client.get_run(version.run_id).data
    require_same_versions(run.tags)
    hours = load(run.params["data_commit"])
    _, again = fit(hours, pd.Timestamp(run.params["last_training_day"]))
    stored = forecast_like(load_model(folder, version), hours, again.index)
    difference = (again - stored).abs()
    return {
        "hours": len(difference),
        "different_hours": int(np.count_nonzero(difference)),
        "largest_difference_mw": float(difference.max()),
    }


def require_same_versions(tags: dict[str, str]) -> None:
    """Refuse to train again with other versions, and say how to get the recorded ones."""
    commands = [
        f'"{name}=={tags[f"package.{name}"]}"'
        for name in PACKAGES
        if tags[f"package.{name}"] != installed(name)
    ]
    if tags["elec_fr_commit"] != upstream_commit():
        commands.append(f'"elec-fr @ git+{REPOSITORY}@{tags["elec_fr_commit"]}"')
    if commands:
        raise DataError(f"This run used other versions: pip install {' '.join(commands)}")
