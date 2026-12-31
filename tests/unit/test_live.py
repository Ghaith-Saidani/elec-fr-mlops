import shutil
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest
from conftest import DATA_COMMIT, REPO_COMMIT, small_history
from elec_fr.api import DataError
from toys import RIDGE, TOY_NOON

from elec_mlops import live, train
from elec_mlops.recipes import RECIPES

# 13:07 in Paris on 30 March, the day the clocks change. Tomorrow is the 31st.
NOW = datetime(2025, 3, 30, 11, 7, tzinfo=UTC)
TOMORROW = pd.Timestamp("2025-03-31")


@pytest.fixture(scope="module")
def trained_once(tmp_path_factory):
    folder = tmp_path_factory.mktemp("live") / "state"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(train, "load", lambda commit: small_history())
        patch.setattr(train, "repo_commit", lambda: REPO_COMMIT)
        patch.setattr(train, "REPLAY_DAYS", 1)
        train.train(DATA_COMMIT, "2025-03-28", folder)
    return folder


@pytest.fixture
def folder(tmp_path, trained_once):
    return shutil.copytree(trained_once, tmp_path / "state")


@pytest.fixture
def published():
    """The published files: demand up to the end of yesterday."""
    return small_history(days=91, not_measured_from="2025-03-30")


@pytest.fixture
def api():
    """The interface of RTE a few hours later: demand up to 13:00 today."""
    return small_history(days=91, not_measured_from="2025-03-30 13:00").query(
        "local_date >= '2025-03-01'"
    )


@pytest.fixture
def sources(monkeypatch, published, api):
    """Both sources, which a test can change before the job runs."""
    monkeypatch.setattr(live, "latest_data_commit", lambda: DATA_COMMIT)
    monkeypatch.setattr(train, "load", lambda commit: published)
    monkeypatch.setattr(live, "read_api", lambda day, now: api)


@pytest.fixture(autouse=True)
def holidays(monkeypatch):
    days = pd.Series(pd.to_datetime(["2025-01-01"]))
    monkeypatch.setattr(live, "fetch_holidays", lambda: days)


def stored(folder) -> pd.DataFrame:
    return pd.read_csv(folder / "live" / "2025-03.csv")


def test_stores_every_hour_of_tomorrow_with_its_origin(folder, sources):
    assert live.run(folder, NOW)
    rows = stored(folder)
    assert len(rows) == 24
    assert set(rows["local_time"].str[:10]) == {"2025-03-31"}
    assert set(rows["model_version"]) == {1}
    assert set(rows["recipe"]) == {"ridge-v1"}
    assert set(rows["cutoff_utc"]) == {"2025-03-29T23:00:00"}
    assert set(rows["made_at_utc"]) == {"2025-03-30T11:07:00"}
    assert set(rows["data_commit"]) == {DATA_COMMIT}
    assert set(rows["api_hours"]) == {0}
    assert (rows["checked_hours"] > 600).all()
    assert set(rows["different_hours"]) == {0}


def test_the_live_forecast_is_the_one_of_the_stored_model(folder, sources, published):
    live.run(folder, NOW)
    client = train.state.client(folder)
    model = train.load_model(folder, client.get_model_version(train.MODEL, "1"))
    expected = RIDGE.forecast(model, published, TOMORROW)
    assert np.allclose(stored(folder)["forecast_mw"], expected, atol=0.051)


def test_a_stored_day_is_never_rewritten(folder, sources, published):
    live.run(folder, NOW)
    before = (folder / "live" / "2025-03.csv").read_bytes()
    published["demand_mw"] += 5_000
    assert not live.run(folder, NOW.replace(hour=15))
    assert (folder / "live" / "2025-03.csv").read_bytes() == before


def test_a_missed_day_stays_missing(folder, sources, monkeypatch, published):
    live.run(folder, NOW)
    # Nothing runs on the 31st. On 1 April, only 2 April can be forecast.
    longer = small_history(days=95, not_measured_from="2025-04-01")
    monkeypatch.setattr(train, "load", lambda commit: longer)
    monkeypatch.setattr(live, "read_api", lambda day, now: longer)
    live.run(folder, datetime(2025, 4, 1, 10, 37, tzinfo=UTC))
    april = pd.read_csv(folder / "live" / "2025-04.csv")
    assert set(april["local_time"].str[:10]) == {"2025-04-02"}
    assert set(stored(folder)["local_time"].str[:10]) == {"2025-03-31"}


def test_hours_not_published_yet_come_from_the_api(folder, sources, monkeypatch, published):
    # elec-fr-platform is late: its files stop two days ago.
    late = published[published["local_date"] <= "2025-03-30"].copy()
    late.loc[late["local_date"] >= "2025-03-29", "demand_mw"] = None
    monkeypatch.setattr(train, "load", lambda commit: late)
    live.run(folder, NOW)
    rows = stored(folder)
    # 24 hours of demand, and 24 hours of temperature for tomorrow.
    assert set(rows["api_hours"]) == {48}
    assert rows["forecast_mw"].notna().all()


def test_a_noon_recipe_receives_the_morning_of_today(folder, sources, published, api):
    hours, facts = live.gather(published, api, TOMORROW, TOY_NOON.cutoff_hour)
    known = TOY_NOON.inputs(hours, TOMORROW)[0]
    measured = known[known["demand_mw"].notna()]
    assert measured["local_time"].max() == pd.Timestamp("2025-03-30 11:00")
    assert facts["api_hours"] == 11  # 00:00 to 11:00, without the hour lost to the clocks
    model = TOY_NOON.train(hours, pd.Timestamp("2025-03-15"))
    assert TOY_NOON.forecast(model, hours, TOMORROW).notna().all()


def test_refuses_to_run_before_the_cutoff(folder, sources, monkeypatch):
    monkeypatch.setitem(RECIPES, "ridge-v1", replace(RIDGE, cutoff_hour=14))
    with pytest.raises(DataError, match="cutoff"):
        live.run(folder, NOW)


def test_works_when_the_api_is_down_if_the_files_are_enough(folder, sources, monkeypatch):
    def down(day, now):
        raise DataError("HTTP 503")

    monkeypatch.setattr(live, "read_api", down)
    live.run(folder, NOW)
    assert set(stored(folder)["checked_hours"]) == {0}


def test_refuses_when_the_last_hour_before_the_cutoff_is_missing(folder, sources, published, api):
    for source in (published, api):
        source.loc[source["local_time"] == "2025-03-29 23:00", "demand_mw"] = None
    with pytest.raises(DataError, match="last hour"):
        live.run(folder, NOW)
    assert not (folder / "live").exists()


def test_refuses_when_both_sources_disagree(folder, sources, api):
    api.loc[api["local_date"] >= "2025-03-20", "demand_mw"] += 500
    with pytest.raises(DataError, match="differ"):
        live.run(folder, NOW)


def test_a_few_revised_hours_are_counted_and_accepted(folder, sources, api):
    api.loc[api["local_time"] == "2025-03-29 22:00", "demand_mw"] += 500
    live.run(folder, NOW)
    assert set(stored(folder)["different_hours"]) == {1}


def test_a_new_status_is_not_a_disagreement(folder, sources, api):
    # Once a month RTE replaces real-time data by consolidated data, about 1 GW higher.
    api["demand_mw"] += 1_000
    api["data_status"] = "consolidated"
    live.run(folder, NOW)


def test_refuses_an_impossible_forecast(folder, sources, monkeypatch):
    monkeypatch.setattr(live, "PLAUSIBLE_MW", (0, 1_000))
    with pytest.raises(DataError, match="out of range"):
        live.run(folder, NOW)
    assert not (folder / "live").exists()


def test_hourly_values_are_built_like_the_published_ones():
    times = pd.date_range("2026-12-01", periods=8, freq="15min", tz="UTC")
    quarters = pd.DataFrame(
        {
            "date_heure": times,
            "nature": ["Données temps réel"] * 4 + ["Données consolidées"] * 4,
            # The values at :15 and :45 are ignored. A missing half hour gives no value.
            "consommation": [50_000, 1, 51_000, 1, 52_000, 1, None, 1],
            "prevision_j1": [49_000, None, 49_100, None, 49_200, None, 49_300, None],
        }
    )
    hours = live.hourly_demand(quarters)
    assert hours["demand_mw"].iloc[0] == 50_500
    assert hours["demand_mw"].isna().tolist() == [False, True]
    assert hours["rte_forecast_mw"].tolist() == [49_050, 49_250]
    assert hours["data_status"].tolist() == ["real_time", "consolidated"]


def test_the_national_temperature_needs_every_city():
    times = pd.date_range("2026-12-01", periods=2, freq="h", tz="UTC")
    cities = pd.DataFrame(
        [
            {"time": time, "city": city, live.open_meteo.FORECAST: 10.0}
            for time in times
            for city in live.open_meteo.CITIES
        ]
    )
    cities.loc[cities["city"] == "Paris", live.open_meteo.FORECAST] = [20.0, float("nan")]
    temperature = live.hourly_temperature(cities)
    assert temperature.iloc[0] == pytest.approx((18.4 * 20 + 47.9 * 10) / 66.3)
    assert temperature.isna().tolist() == [False, True]


@pytest.mark.parametrize(
    "now, demand, weather",
    [
        # Weather goes up to tomorrow, demand only to now.
        ("2026-12-31T11:37", ["2026-12"], ["2026-12", "2027-01"]),
        ("2027-01-05T11:37", ["2026-12", "2027-01"], ["2026-12", "2027-01"]),
        ("2027-01-25T11:37", ["2027-01"], ["2027-01"]),
    ],
)
def test_reads_only_the_months_that_are_needed(now, demand, weather):
    now = datetime.fromisoformat(f"{now}+00:00")
    months = live.months_needed(live.tomorrow_in_paris(now), now)
    assert [[f"{month:%Y-%m}" for month in part] for part in months] == [demand, weather]
