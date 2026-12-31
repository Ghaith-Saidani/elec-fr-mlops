"""Prometheus and Grafana in the test cluster, and a check that the dashboards are filled."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from elec_fr.api import DataError

from elec_mlops import bundle, cluster

FILES = cluster.FILES / "monitoring"
PROMETHEUS = "http://127.0.0.1:30090"
GRAFANA = "http://127.0.0.1:30030"
SOURCE = {"type": "prometheus", "uid": "prometheus"}
# These may be empty, but only while no live day was scored.
NEEDS_LIVE_DAYS = ("elec_live_mae_mw", "elec_live_bias_mw")
WAIT_SECONDS = 180


def install() -> None:
    cluster.kubectl("apply", "-k", str(FILES))
    for name in ("prometheus", "grafana"):
        cluster.kubectl("rollout", "status", f"deployment/{name}", "--timeout=300s")


def get(url: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as answer:
        return json.load(answer)


def dashboards() -> dict[str, dict]:
    files = sorted((FILES / "dashboards").glob("*.json"))
    return {file.stem: json.loads(file.read_text("utf-8")) for file in files}


def ask_grafana(query: str) -> list[float]:
    """The values that a panel would show now, asked in the way of a visitor without an account."""
    body = {
        "from": "now-5m",
        "to": "now",
        "queries": [{"refId": "A", "datasource": SOURCE, "expr": query, "instant": True}],
    }
    result = get(f"{GRAFANA}/api/ds/query", body)["results"]["A"]
    if "error" in result:
        raise DataError(f"{query}: {result['error']}")
    return [frame["data"]["values"][1][-1] for frame in result["frames"] if frame["data"]["values"]]


def unhealthy_targets() -> list[str]:
    active = get(f"{PROMETHEUS}/api/v1/targets?state=active")["data"]["activeTargets"]
    problems = [
        f"{target['scrapeUrl']} is {target['health']}: {target['lastError']}"
        for target in active
        if target["health"] != "up"
    ]
    jobs = [target["labels"]["job"] for target in active]
    if jobs.count("api") != 2 or jobs.count("live") != 1:
        problems.append(f"the targets are {sorted(jobs)}, not two api and one live")
    return problems


def empty_panels(ask: Callable[[str], list[float]]) -> tuple[list[str], list[str]]:
    """Panels without a value: those that should have one, and those that wait for a live day."""
    days = ask("elec_live_scored_days")
    waiting_allowed = days == [0]
    wrong, waiting = [], []
    for name, board in dashboards().items():
        for panel in board["panels"]:
            for target in panel["targets"]:
                values = [value for value in ask(target["expr"]) if value is not None]
                if values:
                    continue
                needs_days = any(metric in target["expr"] for metric in NEEDS_LIVE_DAYS)
                found = waiting if needs_days and waiting_allowed else wrong
                found.append(f"{name}: {panel['title']}")
    return wrong, waiting


def problems() -> tuple[list[str], list[str]]:
    try:
        loaded = {item["uid"] for item in get(f"{GRAFANA}/api/search?type=dash-db")}
        missing = [f"dashboard {name} is not loaded" for name in set(dashboards()) - loaded]
        wrong, waiting = empty_panels(ask_grafana)
        return [*missing, *unhealthy_targets(), *(f"empty: {name}" for name in wrong)], waiting
    except urllib.error.HTTPError as error:
        return [f"{error.url}: HTTP {error.code} {error.read()[:200]!r}"], []
    except OSError as error:
        return [repr(error)], []


def check(folder: Path) -> None:
    """Send requests until every panel has a value. Fails after three minutes."""
    champion = bundle.load(folder)
    deadline = time.monotonic() + WAIT_SECONDS
    with cluster.Traffic([champion]) as traffic:
        while (found := problems())[0]:
            if time.monotonic() > deadline:
                raise DataError("The monitoring is not complete:\n" + "\n".join(found[0]))
            time.sleep(5)
    traffic.require_no_failure()
    count = sum(len(board["panels"]) for board in dashboards().values())
    print(f"{count} panels checked through Grafana, 3 targets up in Prometheus")
    for name in found[1]:
        print(f"empty as expected, no live day was scored yet: {name}")
