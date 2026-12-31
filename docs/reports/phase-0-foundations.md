# Phase 0 report: foundations

31 December 2026.

## Result

The published scores of elec-fr-platform come out of its public files alone, without BigQuery. These are **replays of past days, not live results**.

| Replay | Hours | MAE | Published MAE | Median hourly difference | Largest |
|---|---|---|---|---|---|
| 2025 | 8,759 | 976.7 MW | 976.7 MW | 8.3 MW | 108.3 MW |
| 2026, to 28 December | 8,685 | 941.5 MW | 941.3 MW | 8.6 MW | 90.1 MW |

```powershell
.venv\Scripts\python -m elec_mlops reproduce --year 2026
```

## Why single hours differ

The public demand files round the temperature to 0.1 °C. The original forecasts used the exact value.

To prove it, the national temperature was computed again from the raw city files, without rounding. Every hour of both years then matched the published forecast within 0.05 MW, which is the rounding of the published file itself.

The rounded files are kept: they are simpler, and the average error is the same.

## What identifies a result

| Version | Where it is chosen |
|---|---|
| Data | A full commit id of the `data` branch. Branch names are refused, because they move every day |
| Code of `elec_fr` | The commit in `pyproject.toml`. The holiday list is read from the same commit |

## Checks on the data

The loader stops if an hour is missing or repeated, or if the holiday list does not cover a date. Without this last check, a missing holiday would look like an ordinary day.

## Known limits

- The data is downloaded from GitHub. If elec-fr-platform is deleted or its history rewritten, these results can no longer be reproduced.
- Installing `elec_fr` also installs its BigQuery client, which is not used here.
