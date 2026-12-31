import shutil
from datetime import UTC, datetime

import pytest
from conftest import DATA_COMMIT, REPO_COMMIT, small_history
from elec_fr.api import DataError

from elec_mlops import champion, decisions, promotion, state, train
from elec_mlops.recipes import RECIPES, RIDGE, TREES

# The weekly runs are slow to prepare: one worker does it once for this file.
pytestmark = pytest.mark.xdist_group("champion")

NOW = datetime(2025, 3, 31, 9, 7, tzinfo=UTC)
WEEKS = ("2025-03-13", "2025-03-20", "2025-03-27")


@pytest.fixture(autouse=True)
def small_window(monkeypatch):
    """The invented history has 90 days, and each forecast day costs time: use short windows."""
    shrink(monkeypatch)


def shrink(patch):
    patch.setattr(train, "REPLAY_DAYS", 7)
    patch.setattr(champion, "REFRESH_DAYS", 14)
    patch.setattr(champion, "WINDOW_DAYS", 7)
    patch.setattr(promotion, "MIN_HOURS", 7 * 24)
    patch.setattr(promotion, "MIN_COLD_DAYS", 0)
    patch.setattr(promotion, "MIN_HOLIDAYS", 0)
    # Models trained on so few days move more from one week to the next.
    patch.setattr(promotion, "MAX_CHANGE_MW", 1_000)
    patch.setattr(champion, "judge_promotion", without_empty_groups)


def without_empty_groups(old, new):
    """These weeks have no holiday and no cold day, so those errors do not exist."""
    decision = promotion.judge_promotion(old, new)
    reasons = [r for r in decision.reasons if r.rule not in ("cold days", "holidays")]
    return promotion.Decision(all(r.passed for r in reasons), reasons)


@pytest.fixture(scope="module")
def weeks(tmp_path_factory):
    """The state after one, two and three weekly runs."""
    root = tmp_path_factory.mktemp("weeks")
    with pytest.MonkeyPatch.context() as patch:
        shrink(patch)
        patch.setattr(train, "load", lambda commit: small_history())
        patch.setattr(train, "repo_commit", lambda: REPO_COMMIT)
        folder = root / "0"
        for number, day in enumerate(WEEKS, start=1):
            if number > 1:
                shutil.copytree(folder, root / str(number))
            folder = root / str(number)
            champion.weekly(DATA_COMMIT, day, folder, NOW)
    return root


@pytest.fixture
def after(weeks, tmp_path, history):
    return lambda number: shutil.copytree(weeks / str(number), tmp_path / "state")


def current(folder) -> int:
    return int(champion.current(state.client(folder)).version)


def test_the_first_week_starts_with_the_ridge_and_refuses_the_trees(after):
    folder = after(1)
    assert current(folder) == 1
    (decision,) = decisions.read(folder)
    assert decision["kind"] == "promotion"
    assert not decision["accepted"]
    assert decision["candidate"] == {"version": 2, "recipe": "trees-v1"}
    assert decision["champion_before"] == decision["champion_after"] == 1
    assert [r["rule"] for r in decision["reasons"] if not r["passed"]] == ["margin"]


def test_a_decision_records_what_it_was_based_on(after):
    decision = decisions.read(after(1))[0]
    assert decision["data_commit"] == DATA_COMMIT
    assert decision["repo_commit"] == REPO_COMMIT
    assert decision["window"] == {"first": "2025-03-07", "last": "2025-03-13"}
    assert decision["scores"]["champion"]["mae_mw"] < decision["scores"]["candidate"]["mae_mw"]
    assert decision["limits"]["min_gain"] == promotion.MIN_GAIN
    assert "replay" in decision["note"]


def test_the_same_recipe_on_newer_data_is_a_refresh(after):
    folder = after(2)
    refresh, refusal = decisions.read(folder)[1:]
    assert (refresh["kind"], refresh["accepted"]) == ("refresh", True)
    assert (refresh["champion_before"], refresh["champion_after"]) == (1, 3)
    assert (refusal["kind"], refusal["accepted"]) == ("promotion", False)
    assert current(folder) == 3


def test_a_better_recipe_is_promoted(tmp_path, history, monkeypatch):
    # The trees start as champion here.
    monkeypatch.setattr(champion, "RECIPES", {r.name: r for r in (TREES, RIDGE)})
    champion.weekly(DATA_COMMIT, WEEKS[0], tmp_path / "state", NOW)
    (decision,) = decisions.read(tmp_path / "state")
    assert (decision["kind"], decision["accepted"]) == ("promotion", True)
    assert current(tmp_path / "state") == 2


def test_training_again_on_the_same_data_changes_nothing(after):
    folder = after(2)
    champion.weekly(DATA_COMMIT, WEEKS[1], folder, NOW)
    refresh = decisions.read(folder)[-2]
    assert not refresh["accepted"]
    assert "newer data" in [r["rule"] for r in refresh["reasons"] if not r["passed"]]
    assert current(folder) == 3


def test_damaged_data_is_not_refreshed_into_the_champion(after, history):
    folder = after(1)
    # Half of the demand is lost over two days, and the training believes it.
    history.loc[history["local_date"].between("2025-03-19", "2025-03-20"), "demand_mw"] /= 2
    champion.weekly(DATA_COMMIT, WEEKS[1], folder, NOW)
    refresh = decisions.read(folder)[1]
    assert not refresh["accepted"]
    assert current(folder) == 1


def test_a_version_that_cannot_be_trained_again_stops_the_job(tmp_path, history, monkeypatch):
    monkeypatch.setattr(train, "retrain", lambda number, folder: {"largest_difference_mw": 1.0})
    with pytest.raises(DataError, match="trained again"):
        champion.weekly(DATA_COMMIT, WEEKS[0], tmp_path / "state", NOW)
    assert decisions.read(tmp_path / "state") == []


def test_a_rollback_returns_to_the_previous_champion(after):
    folder = after(3)
    assert current(folder) == 5
    assert champion.rollback(folder, "forecasts too low", NOW) == (5, 3)
    assert current(folder) == 3
    decision = decisions.read(folder)[-1]
    assert (decision["kind"], decision["reason"]) == ("rollback", "forecasts too low")
    assert (decision["champion_before"], decision["champion_after"]) == (5, 3)
    # Once more goes further back, then there is nothing left.
    assert champion.rollback(folder, "still too low", NOW) == (3, 1)
    with pytest.raises(DataError, match="No previous champion"):
        champion.rollback(folder, "again", NOW)
    assert current(folder) == 1


def test_the_next_weekly_run_does_not_undo_a_rollback(after):
    folder = after(2)
    champion.rollback(folder, "too low", NOW)
    champion.weekly(DATA_COMMIT, WEEKS[2], folder, NOW)
    assert current(folder) == 1
    refresh, refusal = decisions.read(folder)[-2:]
    assert not refresh["accepted"]
    assert not refusal["accepted"]
    (failed,) = [r for r in refresh["reasons"] if not r["passed"]]
    assert failed["rule"] == "no hold"
    assert "too low" in failed["text"]


def test_a_release_lets_the_next_run_refresh_again(after):
    folder = after(2)
    champion.rollback(folder, "too low", NOW)
    champion.release(folder, "cause found", NOW)
    assert current(folder) == 1  # a release alone changes no champion
    champion.weekly(DATA_COMMIT, WEEKS[2], folder, NOW)
    assert current(folder) == 5
    # The removed version never comes back.
    assert decisions.previous_champions(decisions.read(folder)) == [1]


def test_a_release_without_a_hold_is_an_error(after):
    with pytest.raises(DataError, match="No rollback"):
        champion.release(after(2), "nothing", NOW)


@pytest.mark.parametrize("action", [champion.rollback, champion.release])
def test_a_reason_is_required(after, action):
    with pytest.raises(DataError, match="reason"):
        action(after(2), "  ", NOW)


def test_a_champion_changed_outside_the_log_is_noticed(after):
    folder = after(2)
    state.client(folder).set_registered_model_alias(train.MODEL, train.CHAMPION, "2")
    with pytest.raises(DataError, match="outside"):
        champion.rollback(folder, "reason", NOW)


def test_an_empty_state_has_no_champion(tmp_path):
    with pytest.raises(DataError, match="No champion"):
        champion.rollback(tmp_path / "state", "reason", NOW)


def test_both_recipes_are_scored_on_the_same_hours():
    hours = small_history(days=10)
    first = hours.assign(forecast_mw=hours["demand_mw"] + 100)
    second = hours.assign(forecast_mw=hours["demand_mw"] - 300)
    second.loc[:4, "forecast_mw"] = None
    hours.loc[10, "demand_mw"] = None
    ours, theirs = champion.scores(first, second)
    assert ours.hours == theirs.hours == 10 * 24 - 5
    assert (ours.mae_mw, theirs.mae_mw) == (pytest.approx(100), pytest.approx(300))
    assert theirs.bias_mw == pytest.approx(-300)
    assert ours.holidays == 1  # 1 January


def test_a_cold_day_is_below_five_degrees_on_average():
    hours = small_history(days=3)
    days = hours["local_date"].dt.day
    hours["temperature_forecast_c"] = days.map({1: 4.9, 2: 5.0, 3: 12.0})
    hours["forecast_mw"] = hours["demand_mw"] + days * 100
    result, _ = champion.scores(hours, hours)
    assert result.cold_days == 1
    assert result.cold_mae_mw == pytest.approx(100)


def test_every_recipe_is_trained_each_week(after):
    versions = state.client(after(1)).search_model_versions(f"name='{train.MODEL}'")
    assert len(versions) == len(RECIPES)
