"""What the service accepts. Everything else is refused, with a message that says what to change.

The caller sends the hours in UTC. Local dates, local hours and holidays are computed here.
"""

from collections import Counter
from datetime import UTC, date, datetime

import pandas as pd
from elec_fr.api import DataError
from elec_fr.forecast import PLAUSIBLE_MW
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

from elec_mlops.recipes import DAY, HOUR, PARIS, Recipe, cutoff_utc
from elec_mlops.source import add_calendar

# Same limits as the tests of elec-fr-platform.
LIMITS = {"demand_mw": PLAUSIBLE_MW, "temperature_forecast_c": (-30, 50)}
MAX_ERRORS = 10  # in one answer
MAX_TIMES = 3  # in one message


class InvalidInput(Exception):
    def __init__(self, errors: list[dict]) -> None:
        super().__init__(errors)
        self.errors = errors[:MAX_ERRORS]
        if len(errors) > MAX_ERRORS:
            self.errors.append(problem(f"{len(errors) - MAX_ERRORS} more errors", kind="more"))


def problem(text: str, *where: str | int, kind: str = "value_error") -> dict:
    """One error, in the format of FastAPI."""
    return {"loc": ["body", *where], "msg": text, "type": kind}


class Strict(BaseModel):
    # Strict: a number written as text is refused.
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Hour(Strict):
    hour_utc: AwareDatetime = Field(description="Start of the hour, with a time zone")
    demand_mw: float | None = Field(
        None, description="Average demand. Empty after the cutoff, or if it is unknown"
    )
    temperature_forecast_c: float | None = Field(
        description="National temperature, as forecast two days ahead. null if it is unknown"
    )

    @field_validator("hour_utc")
    @classmethod
    def full_hour(cls, value: datetime) -> datetime:
        try:
            value = value.astimezone(UTC)
        except OverflowError:
            raise ValueError("this date is out of range") from None
        if value.minute or value.second or value.microsecond:
            raise ValueError("this is not a full hour")
        return value


class PredictRequest(Strict):
    target_date: date = Field(description="Day to forecast, in Paris")
    hours: list[Hour] = Field(
        description="Every hour from `history_days` days before the target date to its end, "
        "in Paris. GET /ready gives `history_days` and the cutoff of the model"
    )


def parse(body: bytes) -> PredictRequest:
    try:
        return PredictRequest.model_validate_json(body)
    except ValidationError as error:
        # Without the input, which could be long or private.
        found = error.errors(include_url=False, include_context=False, include_input=False)
        raise InvalidInput(
            [
                # An unknown field gives its own name, which the caller chose.
                problem(
                    each["msg"],
                    *(part[:50] if isinstance(part, str) else part for part in each["loc"]),
                    kind=each["type"],
                )
                for each in found
            ]
        ) from None


def to_hours(request: PredictRequest, recipe: Recipe, holidays: pd.Series) -> pd.DataFrame:
    """The hours of the request, in order, with the columns that a recipe reads."""
    _require_holidays(request.target_date, recipe, holidays)
    day = pd.Timestamp(request.target_date)
    expected = pd.date_range(
        (day - recipe.history_days * DAY).tz_localize(PARIS),
        (day + DAY).tz_localize(PARIS),
        freq="h",
        inclusive="left",
    ).tz_convert("UTC")
    _require_hours([row.hour_utc for row in request.hours], expected)
    cutoff = cutoff_utc(day, recipe.cutoff_hour)
    _require_values(request.hours, cutoff)

    rows = sorted(request.hours, key=lambda row: row.hour_utc)
    hours = pd.DataFrame({"hour_utc": expected, "local_time": expected.tz_convert(PARIS)})
    hours["local_time"] = hours["local_time"].dt.tz_localize(None)
    for name in LIMITS:
        hours[name] = pd.Series([getattr(row, name) for row in rows], dtype="float64")
    try:
        return add_calendar(hours, holidays)
    except DataError as error:
        raise InvalidInput([problem(str(error), "target_date")]) from None


def _require_holidays(day: date, recipe: Recipe, holidays: pd.Series) -> None:
    """The days before the target need the list too, because the features look back."""
    first, last = holidays.dt.year.min(), holidays.dt.year.max()
    known = first <= day.year <= last
    if not known or (pd.Timestamp(day) - recipe.history_days * DAY).year < first:
        text = (
            f"the holiday list goes from {first} to {last}, and this model also needs "
            f"the {recipe.history_days} days before the target date"
        )
        raise InvalidInput([problem(text, "target_date")])


def _require_hours(given: list[datetime], expected: pd.DatetimeIndex) -> None:
    counts, needed = Counter(given), set(expected.to_pydatetime())
    problems = {
        "missing": needed - counts.keys(),
        "repeated": {time for time, count in counts.items() if count > 1},
        "not needed": counts.keys() - needed,
    }
    errors = [
        problem(
            f"{len(times)} hour{'s' if len(times) > 1 else ''} {name}: {_list(times)}. "
            f"This model needs each hour from {_utc(expected[0])} to {_utc(expected[-1])} once",
            "hours",
        )
        for name, times in problems.items()
        if times
    ]
    if errors:
        raise InvalidInput(errors)


def _require_values(rows: list[Hour], cutoff: pd.Timestamp) -> None:
    errors = []
    for position, row in enumerate(rows):
        for name, (low, high) in LIMITS.items():
            value = getattr(row, name)
            if value is not None and not low <= value <= high:
                errors.append(
                    problem(f"must be in the range {low} to {high}", "hours", position, name)
                )
        end = row.hour_utc + HOUR
        if end > cutoff and row.demand_mw is not None:
            errors.append(
                problem(
                    f"demand after the cutoff, {_utc(cutoff)}: this model does not use it, "
                    "so leave it out",
                    "hours",
                    position,
                    "demand_mw",
                )
            )
        if end == cutoff and row.demand_mw is None:
            errors.append(
                problem(
                    f"the last hour before the cutoff, {_utc(row.hour_utc)}, needs a demand",
                    "hours",
                    position,
                    "demand_mw",
                )
            )
    if errors:
        raise InvalidInput(errors)


def _list(times: set[datetime]) -> str:
    text = ", ".join(_utc(time) for time in sorted(times)[:MAX_TIMES])
    return text + (", ..." if len(times) > MAX_TIMES else "")


def _utc(time: datetime) -> str:
    return time.isoformat().replace("+00:00", "Z")
