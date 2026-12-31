"""Check a running image from the inside. It needs no network, and nothing but Python:

docker exec -i <container> python - < serving/smoke.py

With --pod, it runs in Kubernetes: a pod has a network, but must have no token for the cluster.
"""

import importlib.util
import json
import os
import shutil
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BUNDLE = Path(os.environ["ELEC_MLOPS_BUNDLE"])
SAME_MW = 1e-6


def call(path: str, body: bytes | None = None) -> tuple[int, str]:
    request = urllib.request.Request(f"http://127.0.0.1:8000{path}", data=body)
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def wait_until_ready(seconds: int = 60) -> dict:
    for _ in range(seconds * 5):
        try:
            status, text = call("/ready")
            if status == 200:
                return json.loads(text)
            sys.exit(f"Not ready: {text}")
        except OSError:  # it does not listen yet
            time.sleep(0.2)
    sys.exit(f"No answer after {seconds} s")


def refused(body: dict, expected: str) -> bool:
    status, text = call("/predict", json.dumps(body).encode())
    return status == 422 and expected in text and "Traceback" not in text


def network_is_off() -> bool:
    return [name for _, name in socket.if_nameindex()] == ["lo"]


def can_write(folder: str) -> bool:
    try:
        (Path(folder) / "smoke").write_text("x")
    except OSError:
        return False
    return True


ready = wait_until_ready()
manifest = json.loads((BUNDLE / "manifest.json").read_text())
check = json.loads((BUNDLE / "check.json").read_text())
request, rows = check["request"], check["request"]["hours"]
status, text = call("/predict", json.dumps(request).encode())
answer = json.loads(text)
gaps = [
    abs(row["forecast_mw"] - expected)
    for row, expected in zip(answer["forecast"], check["forecast_mw"], strict=True)
]
metrics = call("/metrics")[1]
last = [*rows[:-1], rows[-1] | {"demand_mw": 50_000}]
no_zone = [rows[0] | {"hour_utc": rows[0]["hour_utc"].removesuffix("Z")}, *rows[1:]]

results = {
    "alive": call("/health")[0] == 200,
    "serves the version of the bundle": ready["model_version"] == manifest["model_version"],
    "same forecast as the export": status == 200 and max(gaps) < SAME_MW,
    "refuses a missing hour": refused(request | {"hours": rows[1:]}, "1 hour missing"),
    "refuses demand after the cutoff": refused(request | {"hours": last}, "after the cutoff"),
    "refuses a time without a zone": refused(request | {"hours": no_zone}, "timezone"),
    "refuses a date without holidays": refused(
        request | {"target_date": "2099-01-01"}, "holiday list"
    ),
    "refuses a large request": call("/predict", b" " * 300_000)[0] == 413,
    "gives its version to Prometheus": f'model_version="{manifest["model_version"]}"' in metrics,
    "is not root": os.getuid() != 0,
    "cannot write": not any(map(can_write, ("/app", "/tmp", "/app/bundle"))),
    "has no pip, Git or compiler": not any(map(shutil.which, ("pip", "git", "gcc"))),
    "has no MLflow, BigQuery or pytest": not any(
        map(importlib.util.find_spec, ("mlflow", "google", "pytest"))
    ),
}
if "--pod" in sys.argv:
    results["has no Kubernetes token"] = not Path("/var/run/secrets/kubernetes.io").exists()
else:
    results["has no network"] = network_is_off()
for name, passed in results.items():
    print(f"{'ok  ' if passed else 'FAIL'}  {name}")
print(f"version {ready['model_version']}, largest difference {max(gaps)} MW")
sys.exit(not all(results.values()))
