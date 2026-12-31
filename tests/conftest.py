import os
import subprocess

# Tests already run in parallel. Read by scikit-learn when it is imported.
os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from elec_mlops import train  # noqa: E402
from elec_mlops.source import add_calendar  # noqa: E402

DATA_COMMIT = "d" * 40
REPO_COMMIT = "c" * 40
NOT_MEASURED_FROM = "2025-03-31"


def small_history(first="2025-01-01", days=90, not_measured_from=NOT_MEASURED_FROM) -> pd.DataFrame:
    """Demand with a daily and a weekly shape, plus noise. The end is not measured yet."""
    local = pd.date_range(first, periods=days * 24, freq="h", tz="Europe/Paris")
    noise = np.random.default_rng(0).normal(size=(2, len(local)))
    temperature = 8 + 4 * np.sin(np.arange(len(local)) / 50) + noise[0]
    demand = 50_000 - 900 * temperature + 3_000 * (local.day_of_week < 5) + 500 * noise[1]
    hours = pd.DataFrame(
        {
            "hour_utc": local.tz_convert("UTC"),
            "local_time": local.tz_localize(None),
            "data_status": "final",
            "demand_mw": demand,
            "baseline_mw": demand + 2_000,
            "rte_forecast_mw": demand - 1_000,
            "temperature_forecast_c": temperature,
        }
    )
    hours.loc[hours["local_time"] >= not_measured_from, "demand_mw"] = None
    return add_calendar(hours, pd.Series(pd.to_datetime(["2025-01-01"])))


@pytest.fixture
def history(monkeypatch):
    """Train on a small invented history instead of the real files."""
    hours = small_history()
    monkeypatch.setattr(train, "load", lambda commit: hours)
    monkeypatch.setattr(train, "repo_commit", lambda: REPO_COMMIT)
    return hours


@pytest.fixture
def remote(tmp_path):
    """An empty repository that plays the part of GitHub."""
    folder = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(folder)], check=True)
    return folder.as_uri()


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "test")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "test@example.com")
