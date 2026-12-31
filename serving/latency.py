"""Measure how long /predict takes. The first requests are left out.

python serving/latency.py --url http://localhost:8000 --example bundle/check.json --clients 1
"""

import argparse
import http.client
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://localhost:8000")
parser.add_argument("--example", type=Path, default=Path("bundle/check.json"))
parser.add_argument("--clients", type=int, default=1, help="requests sent at the same time")
parser.add_argument("--seconds", type=float, default=10)
arguments = parser.parse_args()
body = json.dumps(json.loads(arguments.example.read_text("utf-8"))["request"]).encode()


def client(_: int) -> list[float]:
    """Send one request after the other on one connection. Return the milliseconds."""
    connection = http.client.HTTPConnection(urlsplit(arguments.url).netloc, timeout=30)
    times = []
    end = time.perf_counter() + arguments.seconds
    while (start := time.perf_counter()) < end:
        connection.request("POST", "/predict", body)
        answer = connection.getresponse()
        answer.read()
        if answer.status != 200:
            raise SystemExit(f"HTTP {answer.status}")
        times.append(1_000 * (time.perf_counter() - start))
    return times[5:]


with ThreadPoolExecutor(arguments.clients) as pool:
    times = [each for one in pool.map(client, range(arguments.clients)) for each in one]
cuts = statistics.quantiles(times, n=100, method="inclusive")
print(
    f"clients {arguments.clients}  requests {len(times)}  "
    f"per second {len(times) / arguments.seconds:.0f}  "
    f"median {cuts[49]:.0f} ms  p95 {cuts[94]:.0f} ms  p99 {cuts[98]:.0f} ms  "
    f"max {max(times):.0f} ms"
)
