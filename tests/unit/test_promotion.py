from dataclasses import replace

import pytest

from elec_mlops.promotion import (
    Refresh,
    Scores,
    judge_promotion,
    judge_refresh,
)

CHAMPION = Scores(
    hours=8_700,
    mae_mw=1_000,
    bias_mw=0,
    cold_days=30,
    cold_mae_mw=1_500,
    holidays=11,
    holiday_mae_mw=1_300,
)
BETTER = replace(CHAMPION, mae_mw=900, cold_mae_mw=1_400, holiday_mae_mw=1_200)
REFRESH = Refresh(
    champion_last_day="2026-12-20",
    new_last_day="2026-12-27",
    champion_training_hours=25_000,
    new_training_hours=25_168,
    change_mw=50,
    frozen_mae_mw=1_000,
    weekly_mae_mw=990,
)


def failed(decision) -> list[str]:
    return [reason.rule for reason in decision.reasons if not reason.passed]


def test_a_clearly_better_challenger_is_promoted():
    decision = judge_promotion(CHAMPION, BETTER)
    assert decision.accepted
    assert failed(decision) == []
    assert len(decision.reasons) == 6


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"mae_mw": 1_100}, "margin"),
        ({"mae_mw": 970.1}, "margin"),  # better, but by less than 3%
        ({"cold_mae_mw": 1_576}, "cold days"),
        ({"holiday_mae_mw": 1_431}, "holidays"),
    ],
)
def test_one_failed_rule_is_enough_to_refuse(change, rule):
    decision = judge_promotion(CHAMPION, replace(BETTER, **change))
    assert not decision.accepted
    assert failed(decision) == [rule]


def test_the_limits_themselves_are_accepted():
    limit = replace(CHAMPION, mae_mw=970, cold_mae_mw=1_575, holiday_mae_mw=1_430)
    assert judge_promotion(CHAMPION, limit).accepted


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"hours": 8_321}, "enough hours"),
        ({"cold_days": 9}, "enough cold days"),
        ({"holidays": 7}, "enough holidays"),
    ],
)
def test_too_few_days_to_judge_is_a_refusal(change, rule):
    decision = judge_promotion(replace(CHAMPION, **change), replace(BETTER, **change))
    assert not decision.accepted
    assert failed(decision) == [rule]


def test_every_failed_rule_is_named_with_its_numbers():
    decision = judge_promotion(CHAMPION, replace(CHAMPION, mae_mw=1_641, cold_mae_mw=3_000))
    assert failed(decision) == ["margin", "cold days"]
    text = " ".join(reason.text for reason in decision.reasons)
    assert "1,641" in text
    assert "970" in text


def test_a_missing_score_never_passes():
    missing = float("nan")
    empty = replace(BETTER, mae_mw=missing, cold_mae_mw=missing, holiday_mae_mw=missing)
    assert failed(judge_promotion(CHAMPION, empty)) == ["margin", "cold days", "holidays"]


def test_scores_on_different_hours_cannot_be_compared():
    with pytest.raises(ValueError, match="same"):
        judge_promotion(CHAMPION, replace(BETTER, hours=8_699))


def test_the_same_recipe_could_never_win_a_promotion():
    # The reason why a refresh has its own rules.
    assert failed(judge_promotion(CHAMPION, CHAMPION)) == ["margin"]


def test_an_ordinary_weekly_training_is_a_refresh():
    decision = judge_refresh(REFRESH)
    assert decision.accepted
    assert len(decision.reasons) == 4


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"new_last_day": "2026-12-20"}, "newer data"),
        ({"new_training_hours": 24_999}, "training hours"),
        ({"change_mw": 301}, "forecasts stay close"),
        ({"change_mw": float("nan")}, "forecasts stay close"),
        ({"weekly_mae_mw": 1_051}, "training again helps"),
        ({"weekly_mae_mw": float("nan")}, "training again helps"),
    ],
)
def test_a_suspect_refresh_is_refused(change, rule):
    decision = judge_refresh(replace(REFRESH, **change))
    assert not decision.accepted
    assert failed(decision) == [rule]


def test_an_older_champion_may_differ_more():
    # After a hold or a missed week, forecasts have moved further for good reasons.
    old = replace(REFRESH, champion_last_day="2026-12-13", change_mw=750)
    assert judge_refresh(old).accepted
    assert failed(judge_refresh(replace(old, change_mw=801))) == ["forecasts stay close"]
