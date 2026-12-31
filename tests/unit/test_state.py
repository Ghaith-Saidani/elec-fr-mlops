import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from elec_fr.api import DataError

from elec_mlops import state


def commits(url) -> list[str]:
    command = ["git", "ls-remote", url]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()


def test_the_first_clone_is_empty_and_creates_the_branch_when_saved(tmp_path, remote):
    folder = tmp_path / "state"
    state.clone(folder, remote)
    (folder / "file.txt").write_text("first")
    state.save(folder, "first")
    assert commits(remote)[1] == "refs/heads/state"


def test_a_saved_state_comes_back_in_a_new_clone(tmp_path, remote):
    for number in ("one", "two"):
        folder = tmp_path / number
        state.clone(folder, remote)
        (folder / f"{number}.txt").write_text(number)
        state.save(folder, number)
    state.clone(tmp_path / "check", remote)
    assert {file.name for file in (tmp_path / "check").glob("*.txt")} == {"one.txt", "two.txt"}


def test_files_keep_their_exact_bytes(tmp_path, remote):
    # Git may change line endings on Windows, which would damage a database or a model.
    state.clone(tmp_path / "one", remote)
    (tmp_path / "one" / "file").write_bytes(b"a\nb\r\n")
    state.save(tmp_path / "one", "bytes")
    state.clone(tmp_path / "two", remote)
    assert (tmp_path / "two" / "file").read_bytes() == b"a\nb\r\n"


def test_a_second_writer_is_refused_and_overwrites_nothing(tmp_path, remote):
    for name in ("base", "fast", "slow"):
        state.clone(tmp_path / name, remote)
        if name == "base":
            (tmp_path / name / "file.txt").write_text(name)
            state.save(tmp_path / name, name)
    (tmp_path / "fast" / "file.txt").write_text("fast")
    state.save(tmp_path / "fast", "fast")
    kept = commits(remote)
    (tmp_path / "slow" / "file.txt").write_text("slow")
    with pytest.raises(DataError, match="push"):
        state.save(tmp_path / "slow", "slow")
    assert commits(remote) == kept


def test_an_unreachable_repository_is_not_taken_for_a_first_run(tmp_path):
    with pytest.raises(DataError):
        state.clone(tmp_path / "state", "file:///does-not-exist")
    assert not (tmp_path / "state").exists()


def test_never_touches_an_existing_folder(tmp_path, remote):
    (tmp_path / "state").mkdir()
    with pytest.raises(DataError, match="exists"):
        state.clone(tmp_path / "state", remote)


def test_a_new_database_holds_no_path_of_this_computer(tmp_path):
    # MLflow writes the current folder into its default experiment, even when it is not used.
    state.client(tmp_path)
    with closing(sqlite3.connect(tmp_path / "mlflow.db")) as database:
        locations = database.execute("select artifact_location from experiments").fetchall()
    assert locations
    assert all(location.startswith("mlflow-artifacts:/") for (location,) in locations)


def test_an_artifact_address_becomes_a_file_of_this_clone(tmp_path):
    uri = "mlflow-artifacts:/1/run/artifacts/model.skops"
    expected = tmp_path / "artifacts" / "1" / "run" / "artifacts" / "model.skops"
    assert state.artifact(tmp_path, uri) == expected


@pytest.mark.parametrize(
    "uri", ["mlflow-artifacts:/../../x", "file:///C:/x", "mlflow-artifacts://host/x", "C:/x"]
)
def test_refuses_an_address_outside_the_clone(tmp_path, uri):
    with pytest.raises(DataError, match="address"):
        state.artifact(Path(tmp_path), uri)
