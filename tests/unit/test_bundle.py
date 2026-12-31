import json
import shutil
import tomllib

import pandas as pd
import pytest
import skops.io
from bundles import make_bundle
from conftest import DATA_COMMIT, REPO_COMMIT, small_history
from elec_fr.api import DataError
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from sklearn.linear_model import Ridge
from toys import RIDGE

from elec_mlops import bundle, export, state, train
from elec_mlops.recipes import RECIPES
from elec_mlops.source import ROOT


@pytest.fixture(scope="module")
def made_once(tmp_path_factory):
    hours = small_history()
    model = RIDGE.train(hours, pd.Timestamp("2025-03-15"))
    return make_bundle(
        tmp_path_factory.mktemp("made") / "bundle", RIDGE, model, hours, "2025-03-20"
    )


@pytest.fixture
def folder(tmp_path, made_once):
    return shutil.copytree(made_once, tmp_path / "bundle")


def change_manifest(folder, **values):
    file = folder / bundle.MANIFEST
    file.write_text(json.dumps(json.loads(file.read_text("utf-8")) | values), encoding="utf-8")


def test_loads_what_was_written(folder):
    champion = bundle.load(folder)
    assert champion.recipe is RIDGE
    assert champion.manifest["model_version"] == 7
    assert champion.manifest["cutoff_hour"] == 0
    assert set(champion.manifest["files"]) == {"model.skops", "holidays.csv", "check.json"}
    assert len(champion.holidays) == 2


@pytest.mark.parametrize("name", ["model.skops", "holidays.csv", "check.json"])
def test_refuses_a_changed_file(folder, name):
    content = bytearray((folder / name).read_bytes())
    content[len(content) // 2] ^= 1
    (folder / name).write_bytes(content)
    with pytest.raises(DataError, match=f"{name}.*sha256"):
        bundle.load(folder)


@pytest.mark.parametrize("name", ["model.skops", "holidays.csv", "check.json", "manifest.json"])
def test_refuses_a_missing_file(folder, name):
    (folder / name).unlink()
    with pytest.raises(DataError, match=name):
        bundle.load(folder)


def test_refuses_a_manifest_that_is_not_json(folder):
    (folder / bundle.MANIFEST).write_text("{", encoding="utf-8")
    with pytest.raises(DataError, match="manifest"):
        bundle.load(folder)


def test_refuses_a_file_that_the_manifest_does_not_list(folder):
    change_manifest(folder, files={})
    with pytest.raises(DataError, match="manifest"):
        bundle.load(folder)


def test_refuses_an_unknown_recipe(folder):
    change_manifest(folder, recipe="unknown-v1")
    with pytest.raises(DataError, match="Unknown recipe"):
        bundle.load(folder)


def test_refuses_a_recipe_whose_cutoff_changed(folder):
    # The code of the service and the model would not agree on what is known.
    change_manifest(folder, cutoff_hour=12)
    with pytest.raises(DataError, match="cutoff_hour"):
        bundle.load(folder)


def test_refuses_a_class_outside_the_trust_list(tmp_path):
    example = {"request": {}, "forecast_mw": []}
    # skops itself trusts Ridge, but not Timedelta.
    content = skops.io.dumps({"model": Ridge(), "other": pd.Timedelta})
    facts = {"model_version": 1, "last_training_day": "2025-03-15", "data_commit": "d" * 40}
    folder = tmp_path / "bundle"
    bundle.write(folder, RIDGE, facts, content, b"holiday_date\n2025-01-01\n", example)
    with pytest.raises(DataError, match="trusted"):
        bundle.load(folder)


def test_never_overwrites_a_bundle(folder, made_once):
    before = (folder / bundle.MANIFEST).read_bytes()
    with pytest.raises(DataError, match="already exists"):
        bundle.write(folder, RIDGE, {}, b"", b"", {})
    assert (folder / bundle.MANIFEST).read_bytes() == before


def test_exports_the_champion_of_the_state(history, tmp_path, monkeypatch):
    monkeypatch.setattr(train, "REPLAY_DAYS", 1)
    monkeypatch.setattr(export, "repo_commit", lambda: "e" * 40)
    source = tmp_path / "holidays.csv"
    source.write_text("holiday_date,holiday_name\n2025-01-01,a\n", encoding="utf-8")
    monkeypatch.setattr(export, "holidays_file", lambda: source)
    folder, output = tmp_path / "state", tmp_path / "bundle"
    train.train(DATA_COMMIT, "2025-03-27", folder)
    train.train(DATA_COMMIT, "2025-03-28", folder)  # version 2 is not the champion

    before = {file: file.read_bytes() for file in folder.rglob("*") if file.is_file()}
    manifest = export.export(folder, output)
    assert {file: file.read_bytes() for file in before} == before

    assert manifest["model_version"] == 1
    assert manifest["last_training_day"] == "2025-03-27"
    assert manifest["data_commit"] == DATA_COMMIT
    assert manifest["training_commit"] == REPO_COMMIT
    assert manifest["export_commit"] == "e" * 40
    assert manifest["packages"]["numpy"]
    champion = bundle.load(output)
    client = state.client(folder)
    stored = train.load_model(folder, client.get_model_version(train.MODEL, "1"))
    # Two days after the last training day: the first one that the model can really forecast.
    day = pd.Timestamp("2025-03-29")
    assert champion.check["request"]["target_date"] == "2025-03-29"
    assert champion.check["forecast_mw"] == RIDGE.forecast(stored, history, day).tolist()

    # Another version, only when it is asked for.
    assert export.export(folder, tmp_path / "bundle-2", 2)["model_version"] == 2
    with pytest.raises(DataError, match="No version 9"):
        export.export(folder, tmp_path / "bundle-9", 9)


def test_the_example_goes_back_to_a_day_with_every_input(history):
    # The weather of the last two days is not published yet.
    history.loc[history["local_date"] >= "2025-03-28", "temperature_forecast_c"] = None
    model = RIDGE.train(history, pd.Timestamp("2025-03-15"))
    example = export.newest_example(RIDGE, model, history, pd.Timestamp("2025-03-29"))
    assert example["request"]["target_date"] == "2025-03-27"


def test_the_tolerance_is_the_one_of_the_training():
    assert bundle.SAME_MW == train.SAME_MW


def test_every_recipe_can_be_exported_with_its_own_trust_list():
    assert all(recipe.trusted for recipe in RECIPES.values())


def test_the_image_has_the_versions_that_pyproject_allows():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    lines = (ROOT / "serving" / "requirements.txt").read_text("utf-8").splitlines()
    exact = [Requirement(line) for line in lines if not line.startswith("#")]
    versions = {canonicalize_name(each.name): str(each.specifier)[2:] for each in exact}
    asked = [
        *map(Requirement, project["optional-dependencies"]["serving"]),
        *(each for each in map(Requirement, project["dependencies"]) if each.url is None),
    ]
    for each in asked:
        if each.name != "mlflow":  # only used to train and to export
            assert each.specifier.contains(versions[canonicalize_name(each.name)]), each.name
