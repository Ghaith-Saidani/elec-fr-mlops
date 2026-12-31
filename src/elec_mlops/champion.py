"""Who is the champion: the weekly decision, the rollback, and its release.

Every decision is added to the log, refusals included. promotion.py holds the rules.
"""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

import pandas as pd
from elec_fr.api import DataError
from elec_fr.backtest import COLD_DAY, score
from elec_fr.model import Model
from mlflow import MlflowClient
from mlflow.entities.model_registry import ModelVersion
from mlflow.exceptions import MlflowException

from elec_mlops import decisions, promotion, state, train
from elec_mlops.backtest import WORKERS, backtest
from elec_mlops.promotion import Decision, Reason, Refresh, Scores, judge_promotion, judge_refresh
from elec_mlops.recipes import DAY, RECIPES, Recipe
from elec_mlops.train import CHAMPION, MODEL, recipe_of

WINDOW_DAYS = 365
REFRESH_DAYS = 28


@dataclass(frozen=True)
class Trained:
    """A trained model, and what the refresh rules need to know about it."""

    model: Model
    last_day: str
    training_hours: int


def current(client: MlflowClient) -> ModelVersion:
    try:
        return client.get_model_version_by_alias(MODEL, CHAMPION)
    except MlflowException as error:
        raise DataError("No champion in this state") from error


def weekly(data_commit: str, last_training_day: str, folder: Path, now: datetime) -> list[dict]:
    """Train a version with every recipe, then decide on each. Return the new decisions."""
    numbers = []
    for recipe in RECIPES.values():
        number, _ = train.train(data_commit, last_training_day, folder, recipe)
        difference = train.retrain(number, folder)["largest_difference_mw"]
        if not difference <= train.SAME_MW:
            raise DataError(f"Version {number} cannot be trained again: {difference} MW apart")
        numbers.append(number)
    already = len(decisions.read(folder))
    decide(numbers, folder, now)
    return decisions.read(folder)[already:]


def decide(numbers: list[int], folder: Path, now: datetime) -> None:
    """Judge new versions, all trained on the same data. Update the champion and the log."""
    client = state.client(folder)

    def recipe(version: ModelVersion):
        return recipe_of(client.get_run(version.run_id))

    versions = [client.get_model_version(MODEL, str(number)) for number in numbers]
    champion_recipe = recipe(current(client))
    # The refresh comes first, so that a challenger meets the newest champion.
    for version in sorted(versions, key=lambda version: recipe(version) != champion_recipe):
        champion = checked_champion(client, folder)
        if version.version == champion.version:
            continue  # the very first version, champion because nothing else exists
        params = client.get_run(version.run_id).data.params
        hours, last = train.load(params["data_commit"]), pd.Timestamp(params["last_training_day"])
        old, new = recipe(champion), recipe(version)
        if old == new:
            kind, days = "refresh", REFRESH_DAYS
            both = [trained(client, folder, each) for each in (champion, version)]
            facts = refresh_facts(new, hours, last, *both)
            decision, evidence = judge_refresh(facts), asdict(facts)
        else:
            kind, days = "promotion", WINDOW_DAYS
            first = last - (days - 1) * DAY
            # A short window is faster without starting other processes.
            workers = WORKERS if days > REFRESH_DAYS else 1
            rows = [backtest(each, hours, first, last, workers=workers) for each in (old, new)]
            ours, theirs = scores(*rows)
            decision = judge_promotion(ours, theirs)
            evidence = {"champion": asdict(ours), "candidate": asdict(theirs)}
        decision = respect_hold(decision, decisions.hold(decisions.read(folder)))
        after = version if decision.accepted else champion
        if decision.accepted:
            set_champion(client, version, f"{kind} on {now:%Y-%m-%d}")
        decisions.append(
            folder,
            now,
            kind=kind,
            accepted=decision.accepted,
            champion_before=int(champion.version),
            champion_after=int(after.version),
            champion_recipe=old.name,
            candidate={"version": int(version.version), "recipe": new.name},
            reasons=[asdict(reason) for reason in decision.reasons],
            scores=evidence,
            window={"first": f"{last - (days - 1) * DAY:%Y-%m-%d}", "last": f"{last:%Y-%m-%d}"},
            limits={name.lower(): v for name, v in vars(promotion).items() if name.isupper()},
            data_commit=params["data_commit"],
            repo_commit=client.get_run(version.run_id).data.tags["repo_commit"],
            note="scores are a replay of past days, not live results",
        )


def scores(champion: pd.DataFrame, challenger: pd.DataFrame) -> tuple[Scores, Scores]:
    """Score two backtests on the hours where both have a forecast."""
    temperature = champion.groupby("local_date")["temperature_forecast_c"].transform("mean")
    groups = champion.assign(is_cold=temperature < COLD_DAY)
    scored = (
        champion["demand_mw"].notna()
        & champion["forecast_mw"].notna()
        & challenger["forecast_mw"].notna()
    )
    groups = groups[scored]

    def of(rows: pd.DataFrame) -> Scores:
        demand, forecast = groups["demand_mw"], rows.loc[scored, "forecast_mw"]
        parts = {name: groups[name] for name in ("is_cold", "is_holiday")}
        total = score(demand, forecast)
        cold, holiday = (score(demand[part], forecast[part]) for part in parts.values())
        cold_days, holidays = (
            int(groups.loc[part, "local_date"].nunique()) for part in parts.values()
        )
        return Scores(
            hours=total["hours"],
            mae_mw=float(total["mae_mw"]),
            bias_mw=float(total["bias_mw"]),
            cold_days=cold_days,
            cold_mae_mw=float(cold["mae_mw"]),
            holidays=holidays,
            holiday_mae_mw=float(holiday["mae_mw"]),
        )

    return of(champion), of(challenger)


def trained(client: MlflowClient, folder: Path, version: ModelVersion) -> Trained:
    params = client.get_run(version.run_id).data.params
    return Trained(
        train.load_model(folder, version),
        params["last_training_day"],
        int(params["training_hours"]),
    )


def refresh_facts(
    recipe: Recipe, hours: pd.DataFrame, last: pd.Timestamp, champion: Trained, new: Trained
) -> Refresh:
    """Measure what the refresh rules need. No stored model is scored: both saw these days."""
    first = last - (REFRESH_DAYS - 1) * DAY
    before, after = (
        train.forecast_all(recipe, each.model, hours, last) for each in (champion, new)
    )
    recent = hours.loc[before.index, "local_date"] >= first
    change = (after - before)[recent].abs().mean()

    # Older models of the same recipe can be scored, because they never saw these days.
    frozen, weekly = scores(
        backtest(recipe, hours, first, last, retrain=f"{REFRESH_DAYS}D"),
        backtest(recipe, hours, first, last, retrain="7D"),
    )
    return Refresh(
        champion_last_day=champion.last_day,
        new_last_day=new.last_day,
        champion_training_hours=champion.training_hours,
        new_training_hours=new.training_hours,
        change_mw=float(change),
        frozen_mae_mw=frozen.mae_mw,
        weekly_mae_mw=weekly.mae_mw,
    )


def respect_hold(decision: Decision, hold: dict | None) -> Decision:
    """After a rollback, nothing changes until a person releases it."""
    if hold is None:
        return decision
    text = f"no automatic change since the rollback of {hold['date_utc'][:10]}: {hold['reason']}"
    return replace(
        decision, accepted=False, reasons=[Reason("no hold", False, text), *decision.reasons]
    )


def rollback(folder: Path, reason: str, now: datetime) -> tuple[int, int]:
    """Return to the previous champion, and stop automatic changes. Return both versions."""
    require_reason(reason)
    client = state.client(folder)
    champion = checked_champion(client, folder)
    previous = decisions.previous_champions(decisions.read(folder))
    if not previous:
        raise DataError(f"No previous champion before version {champion.version}")
    version = client.get_model_version(MODEL, str(previous[-1]))
    train.load_model(folder, version)  # fails now rather than in the daily job
    set_champion(client, version, f"rollback on {now:%Y-%m-%d}")
    log_action(folder, now, "rollback", reason, int(champion.version), int(version.version))
    return int(champion.version), int(version.version)


def release(folder: Path, reason: str, now: datetime) -> None:
    """Allow automatic changes again. The champion stays until the next weekly run."""
    require_reason(reason)
    champion = int(checked_champion(state.client(folder), folder).version)
    if decisions.hold(decisions.read(folder)) is None:
        raise DataError("No rollback is waiting for a release")
    log_action(folder, now, "release", reason, champion, champion)


def log_action(folder, now, kind: str, reason: str, before: int, after: int) -> None:
    decisions.append(
        folder,
        now,
        kind=kind,
        accepted=True,
        champion_before=before,
        champion_after=after,
        reason=reason.strip(),
    )


def checked_champion(client: MlflowClient, folder: Path) -> ModelVersion:
    """The champion of MLflow, if the log agrees."""
    champion = current(client)
    log = decisions.read(folder)
    if log and log[-1]["champion_after"] != int(champion.version):
        raise DataError(
            f"Version {champion.version} became champion outside the log, "
            f"which says {log[-1]['champion_after']}"
        )
    return champion


def set_champion(client: MlflowClient, version: ModelVersion, reason: str) -> None:
    client.set_registered_model_alias(MODEL, CHAMPION, version.version)
    client.set_model_version_tag(MODEL, version.version, "champion_reason", reason)


def require_reason(reason: str) -> None:
    if not reason.strip():
        raise DataError("Give a reason: it is written in the decision log")
