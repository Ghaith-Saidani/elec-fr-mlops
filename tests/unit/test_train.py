import pickle
import shutil
import subprocess

import pandas as pd
import pytest
import skops.io
from conftest import DATA_COMMIT, REPO_COMMIT, small_history
from elec_fr.api import DataError
from elec_fr.backtest import train_and_predict
from elec_fr.features import build_features

from elec_mlops import source, state, train

LAST = "2025-03-29"


@pytest.fixture(scope="module")
def trained_once(tmp_path_factory):
    folder = tmp_path_factory.mktemp("origin") / "state"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(train, "load", lambda commit: small_history())
        patch.setattr(train, "repo_commit", lambda: REPO_COMMIT)
        return folder, train.train(DATA_COMMIT, LAST, folder)[0]


@pytest.fixture
def trained(tmp_path, history, trained_once):
    """A trained state, copied to a new place for each test."""
    folder, number = trained_once
    return shutil.copytree(folder, tmp_path / "state"), number


def version(folder, number=1):
    return state.client(folder).get_model_version(train.MODEL, str(number))


def run(folder, number=1):
    return state.client(folder).get_run(version(folder, number).run_id)


def test_a_version_records_everything_needed_to_train_it_again(trained):
    folder, number = trained
    assert number == 1
    logged = run(folder)
    assert logged.info.status == "FINISHED"
    assert logged.data.params["data_commit"] == DATA_COMMIT
    assert logged.data.params["last_training_day"] == LAST
    assert logged.data.tags["repo_commit"] == REPO_COMMIT
    assert logged.data.tags["elec_fr_commit"] == source.upstream_commit()
    assert logged.data.tags["package.scikit-learn"] == "1.8.0"


def test_the_metrics_say_that_they_are_a_replay(trained):
    logged = run(trained[0]).data
    assert logged.metrics
    assert all(name.startswith("replay_28d_") for name in logged.metrics)
    assert logged.metrics["replay_28d_hours"] == 28 * 24
    # The invented RTE forecast is always 1,000 MW too low.
    assert logged.metrics["replay_28d_rte_mae_mw"] == pytest.approx(1_000)
    assert "not live" in logged.tags["metrics"]


def test_the_stored_model_forecasts_like_elec_fr(trained, history):
    model = train.load_model(trained[0], version(trained[0]))
    features = build_features(history)
    rows = features.notna().all(axis=1)
    expected = train_and_predict(history, features, rows, pd.Timestamp(LAST))
    assert (model.predict(features[rows], history.loc[rows, "local_hour"]) == expected).all()


def test_nothing_after_the_last_training_day_is_used(tmp_path, history):
    train.train(DATA_COMMIT, "2025-03-20", tmp_path / "before")
    history.loc[history["local_date"] > "2025-03-20", "demand_mw"] += 10_000
    train.train(DATA_COMMIT, "2025-03-20", tmp_path / "after")
    before, after = (
        train.load_model(tmp_path / name, version(tmp_path / name)) for name in ("before", "after")
    )
    assert (before.models[19][-1].coef_ == after.models[19][-1].coef_).all()
    metrics = [run(tmp_path / name).data.metrics for name in ("before", "after")]
    assert metrics[0] == metrics[1]


@pytest.mark.parametrize("day", ["2025-03-31", "2025-06-01"])
def test_refuses_a_last_day_without_measured_demand(tmp_path, history, day):
    # Training would silently stop earlier than the day written in the run.
    with pytest.raises(DataError, match="2025-03-30"):
        train.train(DATA_COMMIT, day, tmp_path / "state")
    assert not (tmp_path / "state").exists()


def test_only_the_very_first_version_becomes_champion(trained, history):
    folder, _ = trained
    assert train.train(DATA_COMMIT, "2025-03-30", folder)[0] == 2
    champion = state.client(folder).get_model_version_by_alias(train.MODEL, "champion")
    assert int(champion.version) == 1
    assert "bootstrap" in champion.tags["champion_reason"]
    assert version(folder, 2).aliases == []


def test_training_again_after_a_move_gives_identical_forecasts(tmp_path, trained):
    moved = tmp_path / "elsewhere" / "copy"
    shutil.move(trained[0], moved)
    result = train.retrain(1, moved)
    assert result["hours"] > 1_000
    assert result["largest_difference_mw"] == 0


def test_training_again_notices_other_data(trained, history):
    history.loc[1_000, "demand_mw"] += 5_000
    assert train.retrain(1, trained[0])["largest_difference_mw"] > 1


def test_training_again_with_other_versions_says_what_to_install(trained, monkeypatch):
    client = state.client(trained[0])
    client.set_tag(version(trained[0]).run_id, "package.scikit-learn", "1.7.0")
    client.set_tag(version(trained[0]).run_id, "elec_fr_commit", "e" * 40)
    with pytest.raises(DataError, match="scikit-learn==1.7.0") as error:
        train.retrain(1, trained[0])
    assert "elec-fr-platform@" + "e" * 40 in str(error.value)


def test_a_model_file_cannot_run_code(trained):
    folder, _ = trained
    file = state.artifact(folder, version(folder).source)

    skops.io.dump({"call": subprocess.Popen}, file)
    with pytest.raises(skops.io.exceptions.UntrustedTypesFoundException, match="Popen"):
        train.load_model(folder, version(folder))

    file.write_bytes(pickle.dumps("anything"))
    with pytest.raises(Exception, match="zip"):
        train.load_model(folder, version(folder))


def test_the_database_names_no_folder_of_this_computer(trained_once):
    content = (trained_once[0] / "mlflow.db").read_bytes()
    assert trained_once[0].parent.name.encode() not in content
    assert source.ROOT.name.encode() not in content


def test_the_last_complete_day_ignores_days_still_being_measured(history):
    assert train.last_complete_day(history) == pd.Timestamp("2025-03-30")
    history.loc[history["local_time"] == "2025-03-30 23:00", "demand_mw"] = None
    assert train.last_complete_day(history) == pd.Timestamp("2025-03-29")


def test_refuses_to_train_with_code_that_is_not_committed(tmp_path, remote):
    folder = tmp_path / "repo"
    state.clone(folder, remote)
    (folder / "code.py").write_text("1")
    state.save(folder, "code")
    assert len(source.repo_commit(folder)) == 40
    (folder / "code.py").write_text("2")
    with pytest.raises(DataError, match="commit"):
        source.repo_commit(folder)
