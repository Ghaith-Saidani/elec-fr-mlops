"""The rules that decide which version is the champion. Pure functions: no file, no network.

- A **promotion** changes the recipe. The challenger must be clearly better over a year.
- A **refresh** is the same recipe trained on newer data. Its backtest is the one of the champion,
  so it could never win a promotion. It only has to show that nothing went wrong.

Every limit was chosen on 2025 only. docs/reports/phase-2-champion.md explains each one.
"""

from dataclasses import dataclass
from datetime import date

# Promotion, over the last 365 days.
MIN_GAIN = 0.03  # near-identical recipes differ by 1% by chance, others by up to 2.6%
MAX_COLD_LOSS = 0.05
MAX_HOLIDAY_LOSS = 0.10  # wider, because a year only has 11 holidays
MIN_HOURS = 8_322  # 95% of a year
MIN_COLD_DAYS = 10
MIN_HOLIDAYS = 8

# Refresh.
MAX_CHANGE_MW = 300  # average change of the forecasts, for a champion one week older
MAX_CHANGE_OLD_MW = 800  # the same, for an older champion
MAX_REFRESH_LOSS = 0.05


@dataclass(frozen=True)
class Scores:
    """Errors of a recipe over a year. Each forecast is made by a model that never saw the day."""

    hours: int
    mae_mw: float
    bias_mw: float
    cold_days: int
    cold_mae_mw: float
    holidays: int
    holiday_mae_mw: float


@dataclass(frozen=True)
class Refresh:
    champion_last_day: str  # last training day, such as 2026-12-27
    new_last_day: str
    champion_training_hours: int
    new_training_hours: int
    change_mw: float  # average difference between the forecasts of both models
    frozen_mae_mw: float  # last 28 days, with one model trained before them
    weekly_mae_mw: float  # same days, with a new model every week


@dataclass(frozen=True)
class Reason:
    rule: str
    passed: bool
    text: str


@dataclass(frozen=True)
class Decision:
    accepted: bool
    reasons: list[Reason]


def judge_promotion(champion: Scores, challenger: Scores) -> Decision:
    """Accept a challenger that is clearly better, and not much worse when it matters most."""
    days = [(s.hours, s.cold_days, s.holidays) for s in (champion, challenger)]
    if days[0] != days[1]:
        raise ValueError(f"Not scored on the same hours: {days}")
    return _decide(
        _at_least("enough hours", champion.hours, MIN_HOURS, "hours"),
        _at_least("enough cold days", champion.cold_days, MIN_COLD_DAYS, "cold days"),
        _at_least("enough holidays", champion.holidays, MIN_HOLIDAYS, "holidays"),
        _mae("margin", challenger.mae_mw, champion.mae_mw, -MIN_GAIN),
        _mae("cold days", challenger.cold_mae_mw, champion.cold_mae_mw, MAX_COLD_LOSS),
        _mae("holidays", challenger.holiday_mae_mw, champion.holiday_mae_mw, MAX_HOLIDAY_LOSS),
    )


def judge_refresh(facts: Refresh) -> Decision:
    """Accept the same recipe trained on newer data, unless something looks wrong."""
    age = (
        date.fromisoformat(facts.new_last_day) - date.fromisoformat(facts.champion_last_day)
    ).days
    limit = MAX_CHANGE_MW if age <= 7 else MAX_CHANGE_OLD_MW
    return _decide(
        Reason(
            "newer data",
            age > 0,
            f"trained up to {facts.new_last_day}, champion up to {facts.champion_last_day}",
        ),
        _at_least(
            "training hours", facts.new_training_hours, facts.champion_training_hours, "hours"
        ),
        Reason(
            "forecasts stay close",
            facts.change_mw <= limit,
            f"forecasts move by {facts.change_mw:,.0f} MW on average, limit {limit:,} MW",
        ),
        _mae("training again helps", facts.weekly_mae_mw, facts.frozen_mae_mw, MAX_REFRESH_LOSS),
    )


def _decide(*reasons: Reason) -> Decision:
    return Decision(all(reason.passed for reason in reasons), list(reasons))


def _at_least(rule: str, value: int, minimum: int, unit: str) -> Reason:
    return Reason(rule, value >= minimum, f"{value:,} {unit}, minimum {minimum:,}")


def _mae(rule: str, new: float, reference: float, allowed: float) -> Reason:
    """`allowed` is the accepted change of the error: -0.03 asks for 3% less."""
    limit = reference * (1 + allowed)
    # A missing score is NaN. Every comparison with NaN is false, so it is refused.
    text = f"MAE {new:,.0f} MW against {reference:,.0f} MW, limit {limit:,.0f} MW"
    return Reason(rule, new <= limit, text)
