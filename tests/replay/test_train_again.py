"""Phase 1 is done when a logged run gives identical forecasts, from its recorded versions."""

import pytest

from elec_mlops import state, train
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT


@pytest.mark.replay
def test_a_run_trained_again_on_the_public_data_is_identical(tmp_path, remote, monkeypatch):
    # This test may run on work in progress. The command itself refuses uncommitted code.
    monkeypatch.setattr(train, "repo_commit", lambda: "c" * 40)
    first, second = tmp_path / "first", tmp_path / "second"
    state.clone(first, remote)
    number, _ = train.train(REFERENCE_DATA_COMMIT, "2026-12-27", first)
    state.save(first, "Train")

    state.clone(second, remote)
    result = train.retrain(number, second)
    assert result["hours"] > 25_000
    assert result["different_hours"] == 0
