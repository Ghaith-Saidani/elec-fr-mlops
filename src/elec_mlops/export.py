"""Take the champion out of the state, and write the bundle that goes into the image."""

from pathlib import Path

import pandas as pd
from elec_fr.api import DataError
from elec_fr.model import Model
from mlflow.exceptions import MlflowException

from elec_mlops import bundle, state, train
from elec_mlops.champion import checked_champion
from elec_mlops.recipes import DAY, Recipe
from elec_mlops.source import holidays_file, repo_commit, upstream_commit

FOLDER = Path("bundle")
IMAGE = "elec-fr-demand-api"
# How far back to look for a day whose inputs are all known.
DAYS_BACK = 7


def export(folder: Path, output: Path, number: int | None = None) -> dict:
    """Write the bundle of the champion and return its manifest. The state is only read.

    `number` takes another registered version instead: for a test, never for the real service.
    """
    code = repo_commit()
    client = state.client(folder)
    if number is None:
        version = checked_champion(client, folder)
    else:
        try:
            version = client.get_model_version(train.MODEL, str(number))
        except MlflowException as error:
            raise DataError(f"No version {number} in this state") from error
    run = client.get_run(version.run_id)
    recipe, params, tags = train.recipe_of(run), run.data.params, run.data.tags
    model = train.load_model(folder, version)
    # The first day that the model can really forecast is two days after its training.
    day = pd.Timestamp(params["last_training_day"]) + 2 * DAY
    check = newest_example(recipe, model, train.load(params["data_commit"]), day)
    facts = {
        "model_version": int(version.version),
        "last_training_day": params["last_training_day"],
        "data_commit": params["data_commit"],
        "training_commit": tags["repo_commit"],
        "training_elec_fr_commit": tags["elec_fr_commit"],
        "export_commit": code,
        "export_elec_fr_commit": upstream_commit(),
        "packages": {name: tags[f"package.{name}"] for name in train.PACKAGES},
    }
    content = state.artifact(folder, version.source).read_bytes()
    return bundle.write(output, recipe, facts, content, holidays_file().read_bytes(), check)


def newest_example(recipe: Recipe, model: Model, hours: pd.DataFrame, day: pd.Timestamp) -> dict:
    """The example of `day`, or of a day before if some of its inputs are not published."""
    for back in range(DAYS_BACK):
        example = bundle.example(recipe, model, hours, day - back * DAY)
        values = pd.Series(example["forecast_mw"], dtype=float)
        if len(values) and values.notna().all():
            return example
    raise DataError(f"No day with every input in the {DAYS_BACK} days up to {day:%Y-%m-%d}")
