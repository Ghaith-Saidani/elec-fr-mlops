"""The live results in the text format of Prometheus, published beside the status page.

The daily job already computes them for the page, so Prometheus shows the same numbers and needs
no other program. A value that is not known is left out: it is never written as zero.
"""

import math

from elec_mlops import live_score
from elec_mlops.status_page import WINDOWS, View

FILE = "metrics.txt"
# Compare `rte` with `ours_on_rte_hours`, never with `ours`: RTE may have fewer hours.
COLUMNS = {
    "elec_live_mae_mw": {"ours": "mae", "ours_on_rte_hours": "mae_same_hours", "rte": "rte_mae"},
    "elec_live_bias_mw": {
        "ours": "bias",
        "ours_on_rte_hours": "bias_same_hours",
        "rte": "rte_bias",
    },
}


def render(view: View) -> str:
    lines = []

    def add(name: str, text: str, samples: list[tuple[dict, float]]) -> None:
        lines.extend([f"# HELP {name} {text}", f"# TYPE {name} gauge"])
        for labels, value in samples:
            # No label comes from a free text, so none needs to be escaped.
            shown = ",".join(f'{key}="{label}"' for key, label in labels.items())
            lines.append(f"{name}{{{shown}}} {float(value)!r}")

    add(
        "elec_status_made_timestamp_seconds", "When this was made", [({}, view.made_at.timestamp())]
    )
    add("elec_champion_version", "Version of the champion", [({}, view.champion.version)])
    if view.detectors:
        states = [
            ({"detector": name, "state": detector["state"]}, 1)
            for name, detector in view.detectors.items()
        ]
        add("elec_drift_state", "1 for the current state of each detector", states)
    if view.scored is not None:
        days = view.scored["day"].nunique()
        add("elec_live_scored_days", "Live days with a known demand", [({}, days)])
        if days:
            errors(view, add)
    return "\n".join(lines) + "\n"


def errors(view: View, add) -> None:
    newest = {length: live_score.rolling(view.scored, length).iloc[-1] for length in WINDOWS}
    for name, columns in COLUMNS.items():
        samples = [
            (
                {"forecast": who, "window": f"{length}d", "data_status": row["data_status"]},
                row[column],
            )
            for length, row in newest.items()
            for who, column in columns.items()
            if not math.isnan(row[column])
        ]
        add(name, "Live error in MW, forecast minus demand. Not a replay", samples)
