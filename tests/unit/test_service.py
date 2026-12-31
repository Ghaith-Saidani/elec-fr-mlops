import copy
import json
import subprocess
import sys

import pandas as pd
import pytest
from bundles import client_of, make_bundle
from conftest import small_history
from toys import RIDGE, TOY_NOON

from elec_mlops import bundle, service
from elec_mlops.recipes import RECIPES

SAME_MW = 1e-6
# An ordinary day, and those around the clock changes: 23 hours in March, 25 in October.
SPRING = ["2025-03-20", "2025-03-30", "2025-03-31", "2025-04-01"]
AUTUMN = ["2025-10-25", "2025-10-26", "2025-10-27", "2025-10-28"]
SEASONS = {"spring": ("2025-01-01", "2025-03-15"), "autumn": ("2025-08-01", "2025-10-15")}
EVERY = [*RECIPES.values(), TOY_NOON]


class Seasons(dict):
    """For a recipe and a season: the hours, the model and its bundle. Made when first needed."""

    def __init__(self, folders) -> None:
        self.folders = folders

    def __missing__(self, key):
        name, season = key
        recipe = next(recipe for recipe in EVERY if recipe.name == name)
        first, last = SEASONS[season]
        hours = small_history(first, days=95, not_measured_from="2026-01-01")
        model = recipe.train(hours, pd.Timestamp(last))
        folder = self.folders.mktemp("bundles") / "bundle"
        make_bundle(folder, recipe, model, hours, pd.Timestamp(last) + pd.Timedelta(days=2))
        self[key] = hours, model, folder
        return self[key]


@pytest.fixture(scope="module")
def seasons(tmp_path_factory):
    return Seasons(tmp_path_factory)


@pytest.fixture(autouse=True)
def noon_is_known(monkeypatch):
    monkeypatch.setitem(RECIPES, TOY_NOON.name, TOY_NOON)


@pytest.fixture
def ridge(seasons):
    hours, _, folder = seasons["ridge-v1", "spring"]
    with client_of(folder) as client:
        yield client, bundle.request_for(RIDGE, hours, pd.Timestamp("2025-03-20"))


def refused(client, body, status=422) -> str:
    """The messages of a refused request, as one text."""
    answer = client.post("/predict", content=body if isinstance(body, bytes) else json.dumps(body))
    assert answer.status_code == status, answer.text
    assert "Traceback" not in answer.text
    detail = answer.json()["detail"]
    assert all(set(error) == {"loc", "msg", "type"} for error in detail)
    return " | ".join(f"{error['loc']} {error['msg']}" for error in detail)


def changed(request, position, **values):
    request = copy.deepcopy(request)
    request["hours"][position].update(values)
    return request


# The same forecast as the backtest


@pytest.mark.parametrize(
    "season, day", [("spring", d) for d in SPRING] + [("autumn", d) for d in AUTUMN]
)
@pytest.mark.parametrize("recipe", EVERY, ids=lambda recipe: recipe.name)
def test_gives_the_forecast_of_the_backtest(seasons, recipe, season, day):
    hours, model, folder = seasons[recipe.name, season]
    day = pd.Timestamp(day)
    expected = recipe.forecast(model, hours, day)  # what the backtest and the live job call
    with client_of(folder) as client:
        answer = client.post("/predict", json=bundle.request_for(recipe, hours, day))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    forecast = pd.DataFrame(body["forecast"])
    assert len(forecast) == {"2025-03-30": 23, "2025-10-26": 25}.get(f"{day:%Y-%m-%d}", 24)
    assert (forecast["forecast_mw"] - expected.to_numpy()).abs().max() < SAME_MW
    rows = hours.loc[expected.index]
    assert (pd.to_datetime(forecast["hour_utc"]) == rows["hour_utc"].to_numpy()).all()
    assert (
        forecast["local_time"].str[:19]
        == rows["local_time"].dt.strftime("%Y-%m-%dT%H:%M:%S").to_numpy()
    ).all()
    assert body["target_date"] == f"{day:%Y-%m-%d}"
    assert body["model_version"] == 7
    assert body["recipe"] == recipe.name


def test_tells_the_repeated_hour_of_autumn_apart(seasons):
    hours, _, folder = seasons["ridge-v1", "autumn"]
    with client_of(folder) as client:
        answer = client.post(
            "/predict", json=bundle.request_for(RIDGE, hours, pd.Timestamp("2025-10-26"))
        )
    times = [row["local_time"] for row in answer.json()["forecast"]]
    assert "2025-10-26T02:00:00+02:00" in times
    assert "2025-10-26T02:00:00+01:00" in times


def test_gives_the_cutoff_of_the_recipe(seasons):
    for recipe, cutoff in ((RIDGE, "2025-03-18T23:00:00Z"), (TOY_NOON, "2025-03-19T11:00:00Z")):
        hours, _, folder = seasons[recipe.name, "spring"]
        with client_of(folder) as client:
            request = bundle.request_for(recipe, hours, pd.Timestamp("2025-03-20"))
            assert client.post("/predict", json=request).json()["cutoff_utc"] == cutoff


def test_the_order_of_the_hours_and_their_offset_do_not_matter(ridge):
    client, request = ridge
    expected = client.post("/predict", json=request).json()
    request["hours"].reverse()
    for row in request["hours"]:
        time = pd.Timestamp(row["hour_utc"]).tz_convert("Asia/Tokyo")
        row["hour_utc"] = time.isoformat()
    assert client.post("/predict", json=request).json() == expected


def test_one_unknown_value_is_handled_like_the_backtest(seasons):
    hours, model, folder = seasons["ridge-v1", "spring"]
    hours = hours.copy()
    hours.loc[hours["local_time"] == "2025-03-13 05:00", "demand_mw"] = None
    day = pd.Timestamp("2025-03-20")
    with client_of(folder) as client:
        body = client.post("/predict", json=bundle.request_for(RIDGE, hours, day)).json()
    assert body["unknown_values"] == 1
    forecast = [row["forecast_mw"] for row in body["forecast"]]
    assert forecast == pytest.approx(RIDGE.forecast(model, hours, day).tolist(), abs=SAME_MW)


# Bad input


def test_refuses_what_is_not_the_expected_json(ridge):
    client, request = ridge
    assert "JSON" in refused(client, b"{")
    assert "JSON" in refused(client, b"")
    assert "JSON" in refused(client, b"\xff\xfe")
    refused(client, b"[]")
    refused(client, b"[" * 5_000)
    assert "target_date" in refused(client, {"hours": request["hours"]})
    assert "target_date" in refused(client, request | {"target_date": "20 March"})
    assert "target_date" in refused(client, request | {"target_date": 20_000})
    assert "surprise" in refused(client, request | {"surprise": 1})
    assert "hours" in refused(client, request | {"hours": []})


@pytest.mark.parametrize("value", ["50000", True, [], float("nan"), float("inf")])
def test_refuses_a_demand_that_is_not_a_number(ridge, value):
    client, request = ridge
    assert "demand_mw" in refused(client, changed(request, 5, demand_mw=value))


def test_an_error_does_not_repeat_the_input(ridge):
    client, request = ridge
    assert "secret" not in refused(client, changed(request, 5, demand_mw="secret"))


def test_refuses_a_time_without_a_time_zone(ridge):
    client, request = ridge
    text = refused(client, changed(request, 0, hour_utc="2025-03-04T23:00:00"))
    assert "timezone" in text
    assert "hour_utc" in refused(client, changed(request, 0, hour_utc=1_700_000_000))


def test_refuses_a_time_that_is_not_a_full_hour(ridge):
    client, request = ridge
    text = refused(client, changed(request, 0, hour_utc="2025-03-04T23:30:00Z"))
    assert "full hour" in text


@pytest.mark.parametrize("time", ["0001-01-01T00:00:00+10:00", "9999-12-31T23:00:00-10:00"])
def test_refuses_a_time_that_no_calendar_holds(ridge, time):
    client, request = ridge
    assert "hour_utc" in refused(client, changed(request, 0, hour_utc=time))


def test_refuses_missing_repeated_and_unexpected_hours(ridge):
    client, request = ridge
    first, rows = request["hours"][0]["hour_utc"], request["hours"]
    assert first == "2025-03-04T23:00:00Z"
    text = refused(client, request | {"hours": rows[1:]})
    assert "1 hour missing" in text and first in text
    text = refused(client, request | {"hours": [rows[0], *rows]})
    assert "1 hour repeated" in text and first in text
    text = refused(
        client, request | {"hours": [{**rows[0], "hour_utc": "2025-03-04T22:00:00Z"}, *rows]}
    )
    assert "1 hour not needed" in text and "2025-03-04T22:00:00Z" in text


def test_a_long_list_of_missing_hours_stays_short(ridge):
    client, request = ridge
    text = refused(client, request | {"hours": request["hours"][:1]})
    assert "383 hours missing" in text
    assert len(text) < 1_000


def test_many_errors_give_a_short_answer(ridge):
    client, request = ridge
    for row in request["hours"]:
        row["demand_mw"] = "x"
    text = refused(client, request)
    assert len(text) < 3_000
    assert "more" in text


def test_refuses_demand_after_the_cutoff(seasons):
    for recipe, last_known in ((RIDGE, "2025-03-18T22:00:00Z"), (TOY_NOON, "2025-03-19T10:00:00Z")):
        hours, _, folder = seasons[recipe.name, "spring"]
        request = bundle.request_for(recipe, hours, pd.Timestamp("2025-03-20"))
        times = [row["hour_utc"] for row in request["hours"]]
        after = times.index(last_known) + 1
        with client_of(folder) as client:
            assert client.post("/predict", json=request).status_code == 200
            text = refused(client, changed(request, after, demand_mw=50_000))
        assert "after the cutoff" in text and str(after) in text


def test_refuses_when_the_last_hour_before_the_cutoff_is_unknown(ridge):
    client, request = ridge
    last = max(i for i, row in enumerate(request["hours"]) if row["demand_mw"] is not None)
    text = refused(client, changed(request, last, demand_mw=None))
    assert "last hour before the cutoff" in text and "2025-03-18T22:00:00Z" in text


def test_refuses_when_too_many_values_are_unknown(ridge):
    client, request = ridge
    for row in request["hours"][24 * 8 : 24 * 8 + 6]:
        row["demand_mw"] = None
    assert "cannot be forecast" in refused(client, request)
    client, request = ridge
    for row in request["hours"][-6:]:
        row["temperature_forecast_c"] = None
    assert "cannot be forecast" in refused(client, request)


@pytest.mark.parametrize(
    "values, limits",
    [
        ({"demand_mw": 50}, "25000 to 105000"),  # GW instead of MW
        ({"demand_mw": -1}, "25000 to 105000"),
        ({"demand_mw": 1e300}, "25000 to 105000"),
        ({"temperature_forecast_c": 283}, "-30 to 50"),  # kelvin
    ],
)
def test_refuses_implausible_values(ridge, values, limits):
    client, request = ridge
    text = refused(client, changed(request, 5, **values))
    assert limits in text
    assert "'hours', 5" in text


def test_refuses_a_forecast_out_of_range(ridge, monkeypatch):
    client, request = ridge
    monkeypatch.setattr(service, "PLAUSIBLE_MW", (0, 1_000))
    assert "out of range" in refused(client, request)


@pytest.mark.parametrize(
    "day", ["2032-01-01", "9999-12-31", "2024-12-31", "2025-01-10", "0001-01-01"]
)
def test_refuses_a_date_outside_the_holiday_list(ridge, day):
    # The days before the target need the list too: 10 January 2025 looks back into 2024.
    client, request = ridge
    assert "holiday list" in refused(client, request | {"target_date": day})


def test_refuses_a_payload_that_is_too_large(ridge):
    client, request = ridge
    text = refused(client, b" " * (service.MAX_BYTES + 1), status=413)
    assert "bytes" in text
    # Without a declared length, the service must stop reading by itself.
    answer = client.post("/predict", content=(b" " * 100_000 for _ in range(20)))
    assert answer.status_code == 413


# Health, readiness and metrics


def test_ready_describes_the_champion(ridge):
    client, _ = ridge
    assert client.get("/health").json() == {"status": "alive"}
    answer = client.get("/ready")
    assert answer.status_code == 200
    body = answer.json()
    assert body["ready"] is True
    assert body["model_version"] == 7
    assert (body["recipe"], body["cutoff_hour"], body["history_days"]) == ("ridge-v1", 0, 15)


def assert_not_ready(folder, reason):
    with client_of(folder) as client:
        assert client.get("/health").status_code == 200
        answer = client.get("/ready")
        assert answer.status_code == 503
        assert answer.json()["ready"] is False
        assert reason in answer.json()["reason"]
        assert client.post("/predict", json={}).status_code == 503
        metrics = client.get("/metrics").text
    assert "elec_ready 0.0" in metrics
    assert "elec_model_info{" not in metrics


def test_not_ready_without_a_bundle(tmp_path):
    assert_not_ready(tmp_path / "nothing", "manifest.json")


def test_not_ready_when_a_file_was_changed(tmp_path, seasons):
    hours, model, _ = seasons["ridge-v1", "spring"]
    folder = make_bundle(tmp_path / "bundle", RIDGE, model, hours, "2025-03-20")
    (folder / "model.skops").write_bytes(b"other")
    assert_not_ready(folder, "sha256")


def test_not_ready_when_the_model_does_not_forecast_like_the_export(tmp_path, seasons):
    # For example with another version of a package. The files are intact, the result is not.
    hours, model, _ = seasons["ridge-v1", "spring"]
    folder = tmp_path / "bundle"
    make_bundle(tmp_path / "right", RIDGE, model, hours, "2025-03-20")
    example = bundle.example(RIDGE, model, hours, pd.Timestamp("2025-03-20"))
    example["forecast_mw"][3] += 0.001
    right = tmp_path / "right"
    bundle.write(
        folder,
        RIDGE,
        {"model_version": 7, "last_training_day": "2025-03-15", "data_commit": "d" * 40},
        (right / "model.skops").read_bytes(),
        (right / "holidays.csv").read_bytes(),
        example,
    )
    assert_not_ready(folder, "does not forecast")


def test_metrics_count_requests_errors_and_time(ridge):
    client, request = ridge
    client.post("/predict", json=request)
    client.post("/predict", json={})
    client.get("/wp-login.php")
    client.get("/other")
    metrics = client.get("/metrics").text
    assert 'elec_requests_total{endpoint="/predict",status="200"} 1.0' in metrics
    assert 'elec_requests_total{endpoint="/predict",status="422"} 1.0' in metrics
    assert 'elec_request_errors_total{endpoint="/predict",reason="invalid_input"} 1.0' in metrics
    # Unknown addresses share one label: a scanner must not fill Prometheus.
    assert 'elec_requests_total{endpoint="other",status="404"} 2.0' in metrics
    assert "wp-login" not in metrics
    assert 'elec_request_duration_seconds_count{endpoint="/predict"} 2.0' in metrics
    assert "elec_ready 1.0" in metrics
    info = next(line for line in metrics.splitlines() if line.startswith("elec_model_info{"))
    assert 'model_version="7"' in info and 'recipe="ridge-v1"' in info and info.endswith(" 1.0")


def test_an_unexpected_error_shows_nothing_of_the_code(ridge, monkeypatch):
    client, request = ridge

    def fails(*arguments):
        raise RuntimeError("private detail")

    monkeypatch.setattr(service, "forecast", fails)
    text = refused(client, request, status=500)
    assert "private" not in text
    metrics = client.get("/metrics").text
    assert 'elec_requests_total{endpoint="/predict",status="500"} 1.0' in metrics
    assert 'elec_request_errors_total{endpoint="/predict",reason="internal"} 1.0' in metrics


def test_the_service_needs_neither_mlflow_nor_bigquery():
    code = (
        "import sys, elec_mlops.service; "
        "print([m for m in ('mlflow', 'google.cloud.bigquery', 'pyarrow') if m in sys.modules])"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "mlflow" not in result.stdout and "bigquery" not in result.stdout, result.stdout
    assert result.returncode == 0, result.stderr


def test_the_api_describes_its_input(ridge):
    client, _ = ridge
    operation = client.get("/openapi.json").json()["paths"]["/predict"]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["properties"]) == {"target_date", "hours"}
