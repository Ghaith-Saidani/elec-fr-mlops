"""Phase 6: the committed drift limits come out of 2025, and large faults are found quickly."""

import numpy as np
import pytest

from elec_mlops import drift, drift_replay
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT


def numbers(values, name="") -> dict[str, float]:
    if isinstance(values, dict):
        return {
            k: v for key, each in values.items() for k, v in numbers(each, f"{name}/{key}").items()
        }
    return {name: values} if isinstance(values, int | float) else {}


@pytest.mark.replay
def test_drift_limits_are_those_chosen_on_2025():
    committed = drift.read_limits()
    assert numbers(drift_replay.tune(committed["data_commit"])) == pytest.approx(
        numbers(committed), abs=0.11
    )


@pytest.mark.replay
def test_drift_short_evaluation():
    result = drift_replay.evaluate(REFERENCE_DATA_COMMIT, 2025, quick=True)
    print(drift_replay.summary(result))
    alerts = {
        name: len(drift_replay.episodes(result["states"][name]["state"]))
        for name in drift_replay.PARTS
    }
    assert max(alerts.values()) <= drift_replay.MAX_ALERTS
    trials = result["trials"]
    large = trials["fault"].eq("stuck") | (
        trials["fault"].eq("level") & trials["size"].abs().eq(10)
    )
    assert np.isfinite(trials.loc[large, "any"]).all()
    # A change of status alone is information, never drift.
    assert np.isinf(trials.loc[trials["fault"].eq("status") & trials["size"].eq(0), "any"]).all()
