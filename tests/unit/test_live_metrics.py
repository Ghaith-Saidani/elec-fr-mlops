from prometheus_client.parser import text_string_to_metric_families
from test_status_page import NOW, view

from elec_mlops.live_metrics import render


def samples(shown):
    """Read the text as Prometheus does."""
    return {
        (sample.name, *sorted(sample.labels.values())): sample.value
        for family in text_string_to_metric_families(render(shown))
        for sample in family.samples
    }


def test_before_the_first_score_there_is_no_error_and_never_a_zero():
    found = samples(view())
    assert found["elec_live_scored_days",] == 0
    assert not [name for name in found if name[0] in ("elec_live_mae_mw", "elec_live_bias_mw")]


def test_unreadable_data_is_not_zero_scored_days():
    assert ("elec_live_scored_days",) not in samples(view(scored=None, detectors=None))


def test_our_error_and_rte_on_the_same_hours():
    found = samples(view(scored_days=8))
    assert found["elec_live_scored_days",] == 8
    assert found["elec_live_mae_mw", "7d", "ours", "real_time"] == 1234
    assert found["elec_live_bias_mw", "7d", "ours", "real_time"] == 1234
    assert found["elec_live_mae_mw", "7d", "real_time", "rte"] == 700
    assert found["elec_live_mae_mw", "7d", "ours_on_rte_hours", "real_time"] == 1234


def test_a_missing_rte_forecast_gives_no_sample():
    scored = view(scored_days=1).scored
    scored[["rte_error", "same_hours_error"]] = float("nan")
    names = {name[2] for name in samples(view(scored=scored)) if name[0] == "elec_live_mae_mw"}
    assert names == {"ours"}


def test_champion_drift_and_time():
    found = samples(view())
    assert found["elec_champion_version",] == 1
    assert found["elec_drift_state", "alert", "data_drift"] == 1
    assert found["elec_status_made_timestamp_seconds",] == NOW.timestamp()
