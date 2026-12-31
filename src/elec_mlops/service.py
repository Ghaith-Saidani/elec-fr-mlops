"""The API: one champion, loaded from a bundle when it starts. No database and no network.

    uvicorn --factory elec_mlops.service:from_environment

Demand after the cutoff is refused rather than ignored. A caller who sends it believes that it
counts, and would not notice that the forecast was made without it.
"""

import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from elec_fr.api import DataError
from elec_fr.forecast import PLAUSIBLE_MW
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from elec_mlops import bundle
from elec_mlops.bundle import Champion
from elec_mlops.inputs import InvalidInput, PredictRequest, parse, problem, to_hours
from elec_mlops.recipes import PARIS, cutoff_utc

# The only logger that uvicorn shows by default.
log = logging.getLogger("uvicorn.error")

MAX_BYTES = 256 * 1024  # a normal request has about 40 KB
ENDPOINTS = ("/predict", "/health", "/ready", "/metrics")
REASONS = {422: "invalid_input", 413: "too_large", 503: "not_ready", 404: "unknown_address"}
SECONDS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5)
INFO = ("model_version", "recipe", "cutoff_hour", "last_training_day", "data_commit")


class HourForecast(BaseModel):
    hour_utc: datetime
    local_time: datetime
    forecast_mw: float


class Prediction(BaseModel):
    target_date: date
    model_version: int
    recipe: str
    last_training_day: date
    cutoff_utc: datetime
    # Empty inputs before the cutoff. As in the backtest, one alone takes the value before it.
    unknown_values: int
    forecast: list[HourForecast]


class TooLarge(Exception):
    pass


class Metrics:
    """Each application has its own, so that tests do not share counters."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)  # memory and processor time, on Linux
        shared = {"registry": self.registry}
        self.requests = Counter(
            "elec_requests_total", "Requests answered", ["endpoint", "status"], **shared
        )
        self.errors = Counter(
            "elec_request_errors_total",
            "Requests refused or failed",
            ["endpoint", "reason"],
            **shared,
        )
        self.seconds = Histogram(
            "elec_request_duration_seconds",
            "Time to answer",
            ["endpoint"],
            buckets=SECONDS,
            **shared,
        )
        self.ready = Gauge("elec_ready", "1 if a champion can forecast", **shared)
        self.info = Gauge("elec_model_info", "The champion that is served", INFO, **shared)
        # Prometheus cannot see the first error of a counter that did not exist before it.
        for reason in ("invalid_input", "too_large", "not_ready", "internal"):
            self.errors.labels("/predict", reason)

    def answered(self, path: str, status: int, seconds: float) -> None:
        # Unknown addresses share a label, or a scanner could create thousands of series.
        endpoint = path if path in ENDPOINTS else "other"
        self.requests.labels(endpoint, status).inc()
        self.seconds.labels(endpoint).observe(seconds)
        if status >= 400:
            other = "internal" if status >= 500 else "other"
            self.errors.labels(endpoint, REASONS.get(status, other)).inc()


class Measured:
    """Count and time every request, including those that fail."""

    def __init__(self, app, metrics: Metrics) -> None:
        self.app, self.metrics = app, metrics

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start, status = time.perf_counter(), 500

        async def remember(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, remember)
        finally:
            self.metrics.answered(scope["path"], status, time.perf_counter() - start)


def forecast(champion: Champion, request: PredictRequest) -> Prediction:
    """The forecast of the backtest and of the live job, for the hours of the request."""
    recipe, manifest = champion.recipe, champion.manifest
    hours = to_hours(request, recipe, champion.holidays)
    day = pd.Timestamp(request.target_date)
    result = recipe.forecast(champion.model, hours, day)
    rows = hours.loc[result.index]
    if result.isna().any():
        times = ", ".join(f"{t:%H:%M}" for t in rows.loc[result.isna(), "local_time"].iloc[:3])
        text = (
            f"{result.isna().sum()} hours of the target date cannot be forecast ({times}, ...): "
            "too many demands or temperatures are null"
        )
        raise InvalidInput([problem(text, "hours")])
    if not result.between(*PLAUSIBLE_MW).all():
        text = f"these hours give a forecast out of range: {result.min():.0f} to {result.max():.0f}"
        raise InvalidInput([problem(f"{text} MW", "hours")])
    cutoff = cutoff_utc(day, recipe.cutoff_hour)
    known = hours["hour_utc"] < cutoff
    unknown = hours["temperature_forecast_c"].isna().sum() + hours["demand_mw"].isna()[known].sum()
    return Prediction(
        target_date=request.target_date,
        model_version=manifest["model_version"],
        recipe=recipe.name,
        last_training_day=manifest["last_training_day"],
        cutoff_utc=cutoff,
        unknown_values=int(unknown),
        forecast=[
            HourForecast(hour_utc=time, local_time=time.tz_convert(PARIS), forecast_mw=value)
            for time, value in zip(rows["hour_utc"], result, strict=True)
        ],
    )


def load_checked(folder: Path) -> Champion:
    """Load a bundle, and make its example again. Otherwise it is refused.

    The files can be intact and the forecast different, for example with another version of a
    package. Only a real forecast shows it.
    """
    champion = bundle.load(folder)
    expected = champion.check["forecast_mw"]
    try:
        request = parse(json.dumps(champion.check["request"]).encode())
        rows = forecast(champion, request).forecast
    except (InvalidInput, ValueError) as error:
        raise DataError(f"The example of the bundle is refused: {error}") from error
    gaps = [abs(row.forecast_mw - value) for row, value in zip(rows, expected, strict=True)]
    if not max(gaps) < bundle.SAME_MW:
        raise DataError(f"The model does not forecast like the export: {max(gaps)} MW apart")
    return champion


def create_app(folder: Path) -> FastAPI:
    metrics = Metrics()
    champion: Champion | None = None
    reason = "starting"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal champion, reason
        try:
            champion = load_checked(folder)
        except DataError as error:
            reason = str(error)
            log.error("Not ready: %s", error)
        except Exception:
            reason = "the bundle cannot be loaded, see the log"
            log.exception("Not ready")
        else:
            metrics.ready.set(1)
            metrics.info.labels(*(str(champion.manifest[name]) for name in INFO)).set(1)
            log.info("Champion: version %s", champion.manifest["model_version"])
        yield

    app = FastAPI(title="French electricity demand forecast", lifespan=lifespan)
    app.add_middleware(Measured, metrics=metrics)

    @app.exception_handler(InvalidInput)
    async def refuse(request: Request, error: InvalidInput) -> Response:
        return JSONResponse({"detail": error.errors}, 422)

    @app.exception_handler(TooLarge)
    async def refuse_size(request: Request, error: TooLarge) -> Response:
        text = f"the request has more than {MAX_BYTES} bytes"
        return JSONResponse({"detail": [problem(text, kind="too_large")]}, 413)

    @app.exception_handler(Exception)
    async def fail(request: Request, error: Exception) -> Response:
        # uvicorn writes the details to the log. The caller gets none.
        text = "unexpected error, see the log of the service"
        return JSONResponse({"detail": [problem(text, kind="internal")]}, 500)

    # The body is read by hand, to stop at the limit and to give every error the same format.
    schema = PredictRequest.model_json_schema(
        ref_template="#/paths/~1predict/post/requestBody/content/application~1json/schema/$defs/{model}"
    )

    @app.post(
        "/predict",
        response_model=Prediction,
        responses={
            413: {"description": "Request too large"},
            422: {"description": "Invalid input: what to change, field by field"},
            503: {"description": "No champion is loaded"},
        },
        openapi_extra={
            "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}
        },
    )
    async def predict(request: Request):
        """Forecast each hour of a day. Demand after the cutoff of the model is refused."""
        if champion is None:
            return JSONResponse({"detail": [problem(reason, kind="not_ready")]}, 503)
        try:
            body = await _read(request)
        except ClientDisconnect:
            return Response(status_code=400)  # nobody is left to read it
        # In a thread, so that /health still answers during a forecast.
        return await run_in_threadpool(lambda: forecast(champion, parse(body)))

    @app.get("/health")
    async def health() -> dict:
        """The process is alive. It says nothing about the model."""
        return {"status": "alive"}

    @app.get("/ready", responses={503: {"description": "No champion is loaded"}})
    async def ready():
        """A champion is loaded, and it made the forecast of its example again."""
        if champion is None:
            return JSONResponse({"ready": False, "reason": reason}, 503)
        facts = {name: value for name, value in champion.manifest.items() if name != "files"}
        return {"ready": True} | facts

    @app.get("/metrics")
    async def show_metrics() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app


async def _read(request: Request) -> bytes:
    """The body, up to the limit. The declared length can be absent or false."""
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MAX_BYTES:
            raise TooLarge
    return bytes(body)


def from_environment() -> FastAPI:
    return create_app(Path(os.environ.get("ELEC_MLOPS_BUNDLE", "bundle")))
