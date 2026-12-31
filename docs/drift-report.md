# The drift report

`python -m elec_mlops drift` prints one JSON object and writes it to `drift.json`. The alerts and the status page read this file.

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops drift --output drift.json
```

The command succeeds even when it finds an alert: a problem in the data is not a failure of the job. It fails only when the data cannot be read.

Output of 31 December 2026:

```json
{
  "schema": 1,
  "made_at_utc": "2026-12-31T02:43:34Z",
  "data_commit": "eaf4f7107221ebbfd809f19a3a2ac05f6dc66bd0",
  "detectors": {
    "data_drift": {
      "state": "ok",
      "reason": "Marseille: gap moved by +1.32 °C over 1 day, 1.6 times its usual change; demand: gap moved by +1.30 % over 7 days, 1.2 times its usual change",
      "date": "2026-12-30",
      "since": "2026-12-10",
      "parts": {
        "temperature": {
          "state": "ok",
          "reason": "Marseille: gap moved by +1.32 °C over 1 day, 1.6 times its usual change",
          "date": "2026-12-30",
          "since": "2026-12-10"
        },
        "demand": {
          "state": "ok",
          "reason": "demand: gap moved by +1.30 % over 7 days, 1.2 times its usual change",
          "date": "2026-12-30",
          "since": "2026-11-15"
        }
      }
    },
    "performance_drift": {
      "state": "unknown",
      "reason": "no scored live day yet, minimum 14",
      "date": null,
      "since": null,
      "scored_days": 0
    },
    "data_status": {
      "state": "ok",
      "reason": "real_time since 2026-11-01, consolidated before",
      "date": "2026-12-30",
      "since": "2026-11-01",
      "status": "real_time"
    }
  }
}
```

## Fields

| Field | Meaning |
|---|---|
| `schema` | Version of this format. It changes when a field is renamed, removed or changes meaning |
| `made_at_utc` | When the command ran |
| `data_commit` | Commit of the public data that was read |
| `detectors` | Always the same three: `data_drift`, `performance_drift`, `data_status` |

Each detector, and each of the two `parts` of `data_drift`, has:

| Field | Meaning |
|---|---|
| `state` | `ok`, `warning`, `alert` or `unknown` |
| `reason` | One sentence for people. Do not parse it: the text may change, and its numbers change every day |
| `date` | Last day that was judged, in Paris. `null` if there is none |
| `since` | First day of the current state, among the days that were read (130 at most). `null` if there is none |

Also: `performance_drift.scored_days` is the number of live days with a known error, and `data_status.status` is `real_time`, `consolidated`, `final`, or `other` for an unknown name.

## How to use it

- **One issue per detector** in `alert`. The name of the detector identifies it. `since` and `reason` do not, because they can change while the problem stays the same.
- **`unknown` is not `ok`.** It never opens an issue for drift, and it must not close one: nobody knows whether the problem is over. Close only on `ok` or `warning`.
- **`data_drift` takes the most serious state of its two parts**, in this order: `ok`, `unknown`, `warning`, `alert`.
- **`data_status` is information.** It is `ok`, or `unknown` for an unknown name. It never warns.
- **A detector that has nothing newer than 3 days becomes `unknown`**, with the last day it has seen.
- If the file itself is missing or old, look at `made_at_utc`. The command cannot report that it did not run.
