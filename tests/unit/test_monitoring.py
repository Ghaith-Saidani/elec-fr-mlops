"""The parts of the monitoring that need no cluster. CI fills the dashboards in a real one."""

import re

import pytest
import yaml
from elec_fr.api import DataError

from elec_mlops import cluster, live_metrics, monitoring

BOARDS = monitoring.dashboards()
PANELS = [(name, panel) for name, board in BOARDS.items() for panel in board["panels"]]
QUERIES = [target["expr"] for _, panel in PANELS for target in panel["targets"]]


def answers(days, errors):
    def ask(query):
        if query == "elec_live_scored_days":
            return days
        return errors if "elec_live_mae" in query or "elec_live_bias" in query else [1.0]

    return ask


def test_the_live_panels_wait_for_the_first_scored_day():
    wrong, waiting = monitoring.empty_panels(answers([0], []))
    assert wrong == []
    assert waiting == ["live: Mean error, last 7 days", "live: Bias, last 7 days"]


@pytest.mark.parametrize("days", [[3], []])
def test_an_empty_live_panel_is_wrong_in_every_other_case(days):
    wrong, waiting = monitoring.empty_panels(answers(days, []))
    assert "live: Mean error, last 7 days" in wrong
    assert waiting == []


def test_an_empty_api_panel_is_always_wrong():
    wrong, _ = monitoring.empty_panels(lambda query: [0] if "scored_days" in query else [])
    assert "api: Requests per second" in wrong


def test_panels_only_use_metrics_that_exist():
    code = "".join(
        (cluster.ROOT / "src" / "elec_mlops" / name).read_text("utf-8")
        for name in ("service.py", "live_metrics.py")
    )
    used = {
        re.sub("_bucket$", "", name) for query in QUERIES for name in re.findall(r"elec_\w+", query)
    }
    assert used
    assert [name for name in used if f'"{name}"' not in code] == []


def test_a_panel_that_can_be_empty_says_why():
    needs = [
        panel
        for _, panel in PANELS
        if any(name in panel["targets"][0]["expr"] for name in monitoring.NEEDS_LIVE_DAYS)
    ]
    assert len(needs) == 2
    assert all("noValue" in panel["fieldConfig"]["defaults"] for panel in needs)


def test_prometheus_reads_the_file_that_the_daily_job_publishes():
    config = yaml.safe_load((monitoring.FILES / "prometheus.yml").read_text("utf-8"))
    live = next(job for job in config["scrape_configs"] if job["job_name"] == "live")
    assert live["metrics_path"].endswith(f"/{live_metrics.FILE}")


def test_images_are_pinned_and_no_password_is_stored():
    for name in ("prometheus.yaml", "grafana.yaml"):
        text = (monitoring.FILES / name).read_text("utf-8")
        assert re.search(r"image: \S+@sha256:[0-9a-f]{64}\n", text)
        assert "PASSWORD" not in text


def test_the_check_gives_up_with_the_reason(monkeypatch):
    monkeypatch.setattr(monitoring, "WAIT_SECONDS", 0)
    monkeypatch.setattr(monitoring.bundle, "load", lambda folder: None)
    monkeypatch.setattr(monitoring, "problems", lambda: (["empty: api: Replicas ready"], []))
    monkeypatch.setattr(cluster.Traffic, "send", lambda self, champion: None)
    with pytest.raises(DataError, match="Replicas ready"):
        monitoring.check(None)
