import json
from datetime import UTC, datetime

import pytest
from elec_fr.api import DataError

from elec_mlops import decisions, state

NOW = datetime(2026, 12, 28, 10, 7, tzinfo=UTC)


def add(folder, kind, before, after, accepted=True, **more):
    decisions.append(
        folder,
        NOW,
        kind=kind,
        accepted=accepted,
        champion_before=before,
        champion_after=after,
        **more,
    )


def test_a_decision_is_one_line_of_json_with_its_date(tmp_path):
    add(tmp_path, "refresh", 1, 2, reasons=["fine"])
    (line,) = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["date_utc"] == "2026-12-28T10:07:00Z"
    assert decisions.read(tmp_path)[0]["reasons"] == ["fine"]


def test_no_log_yet_means_no_decision(tmp_path):
    assert decisions.read(tmp_path) == []
    assert decisions.previous_champions([]) == []
    assert decisions.hold([]) is None


def test_a_missing_number_is_still_valid_json(tmp_path):
    add(tmp_path, "promotion", 1, 1, accepted=False, scores={"mae_mw": float("nan")})
    assert "NaN" not in (tmp_path / "decisions.jsonl").read_text(encoding="utf-8")
    assert decisions.read(tmp_path)[0]["scores"] == {"mae_mw": None}


def test_previous_champions_follow_every_accepted_change(tmp_path):
    add(tmp_path, "refresh", 1, 2)
    add(tmp_path, "promotion", 2, 2, accepted=False)
    add(tmp_path, "refresh", 2, 4)
    assert decisions.previous_champions(decisions.read(tmp_path)) == [1, 2]
    # A second rollback must go further back, not return to the version that was just removed.
    add(tmp_path, "rollback", 4, 2)
    assert decisions.previous_champions(decisions.read(tmp_path)) == [1]
    add(tmp_path, "release", 2, 2)
    add(tmp_path, "refresh", 2, 6)
    assert decisions.previous_champions(decisions.read(tmp_path)) == [1, 2]


def test_a_rollback_holds_until_it_is_released(tmp_path):
    add(tmp_path, "refresh", 1, 2)
    add(tmp_path, "rollback", 2, 1, reason="too low")
    add(tmp_path, "refresh", 1, 1, accepted=False)
    assert decisions.hold(decisions.read(tmp_path))["reason"] == "too low"
    add(tmp_path, "release", 1, 1)
    assert decisions.hold(decisions.read(tmp_path)) is None


@pytest.mark.parametrize("name", ["decisions.jsonl", "live/2026-12.csv"])
@pytest.mark.parametrize("damage", ["", "changed\n", "first\nchanged\n", None])
def test_saving_refuses_to_rewrite_history(tmp_path, remote, name, damage):
    folder = tmp_path / "state"
    state.clone(folder, remote)
    file = folder / name
    file.parent.mkdir(exist_ok=True)
    file.write_text("first\nsecond\n", newline="\n")
    state.save(folder, "first")
    if damage is None:
        file.unlink()
    else:
        file.write_text(damage, newline="\n")
    with pytest.raises(DataError, match="only be added"):
        state.save(folder, "damage")

    file.write_text("first\nsecond\nthird\n", newline="\n")
    assert state.save(folder, "more")


def test_saving_without_a_change_does_nothing(tmp_path, remote):
    folder = tmp_path / "state"
    state.clone(folder, remote)
    assert state.save(folder, "first")
    assert not state.save(folder, "again")
