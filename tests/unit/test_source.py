import subprocess

import pandas as pd
import pytest
from elec_fr.api import DataError

from elec_mlops import source

HOLIDAYS = pd.Series(pd.to_datetime(["2025-01-01", "2025-12-25", "2026-01-01"]))


def demand(first="2025-01-01", hours=48) -> pd.DataFrame:
    """Rows shaped like the public files, starting at midnight in Paris."""
    local = pd.date_range(first, periods=hours, freq="h", tz="Europe/Paris")
    return pd.DataFrame(
        {
            "hour_utc": local.tz_convert("UTC"),
            "local_time": local.tz_localize(None),
            "data_status": "final",
            "demand_mw": 50_000.0,
            "baseline_mw": 51_000.0,
            "rte_forecast_mw": 49_000.0,
            "temperature_forecast_c": 7.5,
        }
    )


def write_months(root, rows) -> None:
    folder = root / "dashboard" / "demand"
    folder.mkdir(parents=True)
    for month, part in rows.groupby(rows["hour_utc"].dt.strftime("%Y-%m")):
        part.to_parquet(folder / f"{month}.parquet", index=False)


def test_adds_the_columns_that_elec_fr_expects():
    hours = source.add_calendar(demand(), HOLIDAYS)
    assert hours["local_date"].iloc[0] == pd.Timestamp("2025-01-01")
    assert list(hours["local_hour"][:3]) == [0, 1, 2]
    assert set(hours["local_month"]) == {1}
    assert hours.groupby("local_date")["is_holiday"].first().tolist() == [True, False]


def test_the_day_is_the_one_in_paris_not_in_utc():
    # 23:00 UTC on 31 December is already 1 January in Paris.
    first = source.add_calendar(demand(), HOLIDAYS).iloc[0]
    assert first["hour_utc"] == pd.Timestamp("2024-12-31 23:00", tz="UTC")
    assert first["is_holiday"]


def test_refuses_dates_beyond_the_holiday_list():
    # A missing holiday would silently look like an ordinary day.
    with pytest.raises(DataError, match="2027"):
        source.add_calendar(demand("2027-01-01"), HOLIDAYS)


@pytest.mark.parametrize("day, hours", [("2025-03-30", 23), ("2025-10-26", 25)])
def test_clock_changes_keep_every_utc_hour(tmp_path, day, hours):
    write_months(tmp_path, demand(day, hours))
    loaded = source.load_hours(tmp_path, HOLIDAYS)
    assert (loaded["local_date"] == pd.Timestamp(day)).sum() == hours
    assert loaded["hour_utc"].is_unique


def test_months_are_joined_in_order(tmp_path):
    rows = demand("2025-01-30", 24 * 4)
    write_months(tmp_path, rows)
    loaded = source.load_hours(tmp_path, HOLIDAYS)
    assert loaded["hour_utc"].tolist() == rows["hour_utc"].tolist()
    assert loaded.index.tolist() == list(range(len(rows)))


def test_refuses_a_missing_hour(tmp_path):
    write_months(tmp_path, demand().drop(index=5))
    with pytest.raises(DataError, match="gap"):
        source.load_hours(tmp_path, HOLIDAYS)


def test_refuses_an_empty_folder(tmp_path):
    with pytest.raises(DataError, match="No demand file"):
        source.load_hours(tmp_path, HOLIDAYS)


def test_upstream_commit_is_the_one_pinned_in_pyproject():
    commit = source.upstream_commit()
    pyproject = (source.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f"elec-fr-platform@{commit}" in pyproject


@pytest.fixture
def repository(tmp_path):
    """A small local repository with two versions of one file on its `data` branch."""
    folder = tmp_path / "remote"

    def git(*args):
        command = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    folder.mkdir()
    git("init", "-q", "-b", "data")
    git("config", "uploadpack.allowAnySHA1InWant", "true")
    commits = []
    for text in ("old", "new"):
        (folder / "file.txt").write_text(text)
        git("add", ".")
        git("commit", "-q", "-m", text)
        commits.append(git("rev-parse", "HEAD"))
    return folder.as_uri(), commits


def test_fetches_the_exact_commit_not_the_latest(tmp_path, repository):
    url, (old, new) = repository
    cache = tmp_path / "cache"
    assert (source.fetch_data(old, cache, url) / "file.txt").read_text() == "old"
    assert (source.fetch_data(new, cache, url) / "file.txt").read_text() == "new"
    assert source.latest_data_commit(url) == new


def test_a_fetched_commit_is_not_downloaded_again(tmp_path, repository):
    url, (old, _) = repository
    first = source.fetch_data(old, tmp_path / "cache", url)
    assert source.fetch_data(old, tmp_path / "cache", "file:///does-not-exist") == first


def test_a_failed_download_leaves_nothing_behind(tmp_path):
    cache = tmp_path / "cache"
    with pytest.raises(DataError):
        source.fetch_data("a" * 40, cache, "file:///does-not-exist")
    assert list(cache.iterdir()) == []


@pytest.mark.parametrize("commit", ["data", "eaf4f71", "--upload-pack=x", "../x"])
def test_only_accepts_full_commit_ids(tmp_path, commit):
    # A branch name can move, so it cannot identify a version of the data.
    with pytest.raises(ValueError, match="full commit"):
        source.fetch_data(commit, tmp_path)
