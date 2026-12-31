"""The decision log: one line of JSON for each decision, refusals included. Only ever added to.

The history of champions is read from this log, so a rollback needs nothing else.
"""

import json
import math
from datetime import datetime
from pathlib import Path

FILE = "decisions.jsonl"
# These decisions can replace the champion by a new version.
CHANGES = ("promotion", "refresh")


def read(folder: Path) -> list[dict]:
    file = folder / FILE
    if not file.exists():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def append(folder: Path, now: datetime, **decision) -> None:
    line = json.dumps(
        _without_nan({"date_utc": f"{now:%Y-%m-%dT%H:%M:%SZ}"} | decision),
        ensure_ascii=False,
        allow_nan=False,
    )
    with (folder / FILE).open("a", encoding="utf-8", newline="\n") as file:
        file.write(line + "\n")


def previous_champions(log: list[dict]) -> list[int]:
    """Versions to go back to, the most recent last. A rollback removes one from the list."""
    versions = []
    for decision in log:
        if decision["kind"] in CHANGES and decision["accepted"]:
            versions.append(decision["champion_before"])
        elif decision["kind"] == "rollback":
            versions.pop()
    return versions


def hold(log: list[dict]) -> dict | None:
    """The rollback that still blocks automatic changes, if any."""
    for decision in reversed(log):
        if decision["kind"] == "release":
            return None
        if decision["kind"] == "rollback":
            return decision
    return None


def _without_nan(value):
    """JSON has no NaN: a missing number becomes null."""
    if isinstance(value, dict):
        return {name: _without_nan(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_without_nan(item) for item in value]
    return None if isinstance(value, float) and math.isnan(value) else value
