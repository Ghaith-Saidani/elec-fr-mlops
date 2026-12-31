"""Apply the rules to a past year, to choose their limits on 2025 and to test them on 2026."""

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict

import pandas as pd

from elec_mlops import train
from elec_mlops.backtest import WORKERS, backtest
from elec_mlops.champion import WINDOW_DAYS, Trained, refresh_facts, scores
from elec_mlops.promotion import Decision, Reason, Refresh, judge_promotion, judge_refresh
from elec_mlops.recipes import DAY, Recipe, get_recipe


def compare(champion: Recipe, challenger: Recipe, hours: pd.DataFrame, last_day: str) -> Decision:
    """Would this challenger have been promoted at the end of `last_day`?"""
    last = pd.Timestamp(last_day)
    first = last - (WINDOW_DAYS - 1) * DAY
    both = scores(
        *(
            backtest(recipe, hours, first, last, workers=WORKERS)
            for recipe in (champion, challenger)
        )
    )
    table = {
        recipe.name: asdict(score)
        for recipe, score in zip((champion, challenger), both, strict=True)
    }
    print(pd.DataFrame(table).round(0).astype(int).to_string())
    decision = judge_promotion(*both)
    print("Promoted" if decision.accepted else "Refused")
    show_reasons(decision.reasons)
    return decision


def refreshes(recipe: Recipe, data_commit: str, year: int) -> list[Decision]:
    """Judge the refresh of every week of `year`, against the model of the week before."""
    # Monday is the day of the weekly job, so the last training day is a Sunday.
    sundays = pd.date_range(f"{year}-01-01", f"{year}-12-28", freq="W-SUN")
    # The files start in January 2024: the first weeks of 2025 have too little before them.
    sundays = sundays[sundays >= "2025-03-02"]
    train.load(data_commit)  # download once, before the processes start
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        tasks = [(recipe.name, data_commit, sunday) for sunday in sundays]
        facts = list(pool.map(_one_week, tasks))
    decisions = [judge_refresh(week) for week in facts]
    table = pd.DataFrame([asdict(week) for week in facts])
    loss = 100 * (table["weekly_mae_mw"] / table["frozen_mae_mw"] - 1)
    print(f"{sum(d.accepted for d in decisions)} of {len(decisions)} weekly refreshes accepted")
    print(
        f"change of the forecasts: median {table['change_mw'].median():.0f} MW, "
        f"largest {table['change_mw'].max():.0f} MW"
    )
    print(
        f"weekly training against one frozen model, over 28 days: median {loss.median():+.1f}%, "
        f"worst {loss.max():+.1f}%"
    )
    for decision in decisions:
        if not decision.accepted:
            show_reasons(decision.reasons)
    return decisions


def _one_week(task: tuple[str, str, pd.Timestamp]) -> Refresh:
    name, data_commit, sunday = task
    recipe, hours = get_recipe(name), train.load(data_commit)
    both = [
        Trained(
            recipe.train(hours, day), f"{day:%Y-%m-%d}", train.training_hours(recipe, hours, day)
        )
        for day in (sunday - 7 * DAY, sunday)
    ]
    return refresh_facts(recipe, hours, sunday, *both)


def show_reasons(reasons: list[Reason]) -> None:
    for reason in reasons:
        print(f"  {'pass' if reason.passed else 'FAIL'}  {reason.rule:<21} {reason.text}")
