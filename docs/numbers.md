# Where each number comes from

Numbers of the [README](../README.md) and [README.fr](../README.fr.md). Commands start with `.venv\Scripts\python -m elec_mlops`.

| Number | Source |
|---|---|
| 1,386 MW against 954 MW, over 365 days | `compare --last-day 2026-12-30` |
| 20 cold days and 11 holidays in the last year | Same command |
| 3% margin | `MIN_GAIN` in [promotion.py](../src/elec_mlops/promotion.py) |
| 17,448 hours equal to the backtest, within 0.000001 MW | CI, `replay` jobs of the API, and the [phase 3 report](reports/phase-3-serving.md) |
| 0 of 528, and 0 of 436 requests failed | `cluster drill` on a Windows PC, once: [phase 4 report](reports/phase-4-kubernetes.md). CI repeats the test, with other request counts |
| 1 day, 33 trials (stuck sensor); 1 day typically, 2 at worst (2 °C) | `drift-evaluate --year 2026`: [full output](reports/phase-6-results/2026.md) |
| 4 false alarms in 364 days, 0.33 a month | Same command |
| 2% error in demand missed 3 times out of 4 (74% of 66 trials) | Same command |
| 4.6 MB for 52 weekly versions | Measured once, with ridge models only: [phase 1 report](reports/phase-1-tracking.md) |
| 60 days without activity | [GitHub documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) |

The trials of the drift test overlap. They count as 11 independent periods, so "all 33 trials" does not mean "always": the [phase 6 report](reports/phase-6-drift.md) gives the ranges.
