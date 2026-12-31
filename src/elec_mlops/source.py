"""Read the public data of elec-fr-platform, at an exact version.

Two versions identify every result: the commit of the `data` branch, and the commit of the
installed elec_fr package. A branch name is never enough, because it moves every day.
"""

import json
import os
import re
import subprocess
import tempfile
from importlib.metadata import distribution
from pathlib import Path

import pandas as pd
import requests
from elec_fr.api import DataError

ROOT = Path(__file__).parents[2]
CACHE = Path(os.environ.get("ELEC_MLOPS_CACHE", ROOT / ".cache"))
REPOSITORY = "https://github.com/Ghaith-Saidani/elec-fr-platform"
HOLIDAYS_URL = (
    "https://raw.githubusercontent.com/Ghaith-Saidani/elec-fr-platform/"
    "{}/dbt/seeds/french_public_holidays.csv"
)
HOUR = pd.Timedelta(hours=1)


def upstream_commit() -> str:
    """Commit of elec-fr-platform that pip installed. It is chosen in pyproject.toml only."""
    origin = json.loads(distribution("elec-fr").read_text("direct_url.json") or "{}")
    return origin["vcs_info"]["commit_id"]


def repo_commit(root: Path = ROOT) -> str:
    """Commit of this repository. Refuses changed files, because no commit would describe them."""
    if git("-C", str(root), "status", "--porcelain"):
        raise DataError(f"{root} has changes without a commit: commit them before training")
    return git("-C", str(root), "rev-parse", "HEAD").strip()


def latest_data_commit(url: str = REPOSITORY) -> str:
    """Commit at the end of the `data` branch right now."""
    return git("ls-remote", "--exit-code", url, "refs/heads/data").split()[0]


def fetch_data(commit: str, cache: Path = CACHE, url: str = REPOSITORY) -> Path:
    """Return a folder with the `data` branch at `commit`, downloaded once."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"Expected a full commit id, got {commit!r}")
    folder = cache / f"data-{commit}"
    if not folder.exists():
        cache.mkdir(parents=True, exist_ok=True)
        # Renamed at the end only, so that a stopped download is never taken for a complete one.
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            clone = Path(temporary) / "clone"
            git("init", "-q", str(clone))
            git("-C", str(clone), "fetch", "-q", "--depth", "1", url, commit)
            git("-C", str(clone), "-c", "core.autocrlf=false", "checkout", "-q", "FETCH_HEAD")
            clone.rename(folder)
    return folder


def holidays_file(cache: Path = CACHE) -> Path:
    """The list of French public holidays, from the same commit as the elec_fr package."""
    commit = upstream_commit()
    file = cache / f"holidays-{commit}.csv"
    if not file.exists():
        response = requests.get(HOLIDAYS_URL.format(commit), timeout=30)
        response.raise_for_status()
        cache.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_bytes(response.content)
        temporary.replace(file)
    return file


def fetch_holidays(cache: Path = CACHE) -> pd.Series:
    return pd.read_csv(holidays_file(cache), parse_dates=["holiday_date"])["holiday_date"]


def load_hours(data: Path, holidays: pd.Series) -> pd.DataFrame:
    """Read every month of demand, with the columns that elec_fr expects."""
    files = sorted((data / "dashboard" / "demand").glob("*.parquet"))
    if not files:
        raise DataError(f"No demand file in {data}")
    hours = pd.concat([pd.read_parquet(file) for file in files], ignore_index=True)
    steps = hours["hour_utc"].diff().iloc[1:]
    if (steps != HOUR).any():
        raise DataError(f"Demand has a gap or a repeated hour at row {steps.ne(HOUR).idxmax()}")
    return add_calendar(hours, holidays)


def add_calendar(hours: pd.DataFrame, holidays: pd.Series) -> pd.DataFrame:
    """Add the calendar columns that the public files leave out."""
    dates = hours["local_time"].dt.normalize()
    last_year = holidays.dt.year.max()
    if dates.dt.year.max() > last_year:
        raise DataError(f"No holiday list for {dates.dt.year.max()}: it stops in {last_year}")
    return hours.assign(
        local_date=dates,
        local_hour=hours["local_time"].dt.hour,
        local_month=hours["local_time"].dt.month,
        is_holiday=dates.isin(holidays),
    )


def git(*arguments: str) -> str:
    result = subprocess.run(["git", *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise DataError(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout
