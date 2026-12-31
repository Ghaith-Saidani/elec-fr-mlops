"""The state of the project: the MLflow database and the models, on the `state` branch.

MLflow normally stores the full path of each file, which breaks when another computer clones the
branch. Here every address starts with `mlflow-artifacts:/`, which means "in the artifact folder
of this server". `mlflow server` understands it, and `artifact` below does the same without one.
"""

import re
from pathlib import Path

from elec_fr.api import DataError
from mlflow import MlflowClient
from mlflow.store.tracking.sqlalchemy_store import SqlAlchemyStore

from elec_mlops.source import ROOT, git

BRANCH = "state"
FOLDER = ROOT / "state"
URL = "https://github.com/Ghaith-Saidani/elec-fr-mlops"
ARTIFACTS = "mlflow-artifacts:/"


def clone(folder: Path = FOLDER, url: str = URL) -> None:
    """Download the state, or start an empty one if the branch does not exist yet."""
    if folder.exists():
        raise DataError(f"{folder} already exists")
    # Fails if the repository cannot be reached, so a network error never looks like a first run.
    if git("ls-remote", url, f"refs/heads/{BRANCH}"):
        git("clone", "-q", "--depth", "1", "--branch", BRANCH, url, str(folder))
        return
    git("init", "-q", "-b", BRANCH, str(folder))
    git("-C", str(folder), "remote", "add", "origin", url)
    # Git must never change line endings here: these are databases and models.
    (folder / ".gitattributes").write_text("* -text\n", encoding="utf-8", newline="\n")


def save(folder: Path, message: str) -> None:
    """Commit and push. Never forced: if someone else pushed first, this fails."""
    git("-C", str(folder), "add", "--all")
    git("-C", str(folder), "commit", "-q", "-m", message)
    git("-C", str(folder), "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")


def client(folder: Path) -> MlflowClient:
    """Open the MLflow database of `folder`, and create it if needed."""
    folder.mkdir(parents=True, exist_ok=True)
    database = (folder / "mlflow.db").resolve()
    url = f"sqlite:///{database.as_posix()}"
    if not database.exists():
        # MlflowClient would write the current folder of this computer into the new database.
        SqlAlchemyStore(url, ARTIFACTS)
    return MlflowClient(tracking_uri=url, registry_uri=url)


def artifact(folder: Path, uri: str) -> Path:
    """File of this clone behind an address stored by MLflow."""
    path = uri.removeprefix(ARTIFACTS)
    if path == uri or not re.fullmatch(r"\w[\w.-]*(/\w[\w.-]*)*", path):
        raise DataError(f"Not an address of the artifact folder: {uri}")
    return folder / "artifacts" / path
