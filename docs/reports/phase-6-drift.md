# Phase 6 report: drift

31 December 2026.

## Result

Three detectors watch the inputs, the errors and the status of the data. Their limits were chosen on 2025, committed, and then 2026 was replayed once.

**On 2026: a stuck sensor, a temperature offset of 2 °C everywhere or a 10% error in demand is found within 1 or 2 days, with 0.33 false alarms a month. A 2% error in demand is missed 3 times out of 4.**

These are **replays of a past year with faults added on purpose, not live results**.

```powershell
.venv\Scripts\python -m elec_mlops drift-evaluate --year 2026
```

It takes about 5 minutes with 6 processes. `--quick` tries fewer dates. The full outputs are in [2025](phase-6-results/2025.md) and [2026](phase-6-results/2026.md).

## The proof of the order

| Commit | Content |
|---|---|
| `916a389` | Detectors, faults and evaluation |
| `96808c9` | Limits, chosen on 2025 |
| `566a17f` | Results of 2026. The output names the commit it ran on: `96808c9` |

Nothing was adjusted after the 2026 run. `drift-evaluate --year 2026` refuses to run with a change that is not committed.

One exception: a table made while exploring 2024 and 2025 also showed one hour of 1 January 2026, because the files are cut in UTC and the days in Paris. It played no part in a choice.

## Results on 2026

### False alarms: no fault added, 364 days

| Detector | Alerts | A month | 95% range |
|---|---|---|---|
| Data: temperature | 4 | 0.33 | 0.09 to 0.86 |
| Data: demand | 0 | 0.00 | 0 to 0.31 |
| Performance | 0 | 0.00 | 0 to 0.31 |
| **All** | **4** | **0.33** | **0.09 to 0.86** |

The limits allowed 3 alerts a year for each part on 2025, so 9 in total. That year gave 7.

The four alerts of 2026 were checked one by one. **All come from real forecast errors of the weather model, not from broken data.** They still count as false alarms.

| Day | What happened |
|---|---|
| 16 July | Nantes was forecast at 26.5 °C for the late afternoon. The latest value is 33.9 °C |
| 9 August | Bordeaux was forecast about 3 °C too cold all day |
| 3 and 4 November | Toulouse was forecast too cold for a week |
| 28 November | Bordeaux was forecast about 3 °C too warm all day |

### Added faults: 33 start dates, 28 days each

A fault is missed if no alert comes within 28 days. A delay of 1 day means that the first wrong day was enough. The check runs the morning after.

| Fault | Size | Trials | Missed | 95% range | Median delay | Worst delay |
|---|---|---|---|---|---|---|
| Temperature offset, all cities | ±1 °C | 66 | 3% | 0 to 33% | 5 days | missed |
| | ±2 °C | 66 | 0% | 0 to 28% | 1 day | 2 days |
| | ±4 °C | 66 | 0% | 0 to 28% | 1 day | 1 day |
| Temperature offset, one city | ±2 °C | 66 | 23% | 4 to 57% | 6.5 days | missed |
| | ±4 °C | 66 | 0% | 0 to 28% | 1 day | 4 days |
| Offset in both temperatures | ±2 °C | 66 | **42%** | 15 to 74% | 19 days | missed |
| | ±4 °C | 66 | 24% | 5 to 58% | 3 days | missed |
| Stuck sensor, all cities | | 33 | 0% | 0 to 28% | 1 day | 1 day |
| Stuck sensor, one city | | 33 | 0% | 0 to 28% | 1 day | 1 day |
| Level of demand | ±2% | 66 | **74%** | 40 to 95% | missed | missed |
| | ±5% | 66 | 0% | 0 to 28% | 2 days | 15 days |
| | ±10% | 66 | 0% | 0 to 28% | 1 day | 2 days |

**The ranges are wide on purpose.** Trials that start 10 days apart share the same weather, so 66 trials are not 66 independent proofs. The range counts 11 periods, the number of separate 28-day windows. "0% missed" therefore does not mean "never missed".

An alert counts only if the same day has none without the fault. The city of a one-city fault changes from one date to the next.

### Which detector finds what

| Fault | Missed by the data detector | Missed by the performance detector |
|---|---|---|
| Temperature offset ±2 °C | 0% | 42% |
| Offset in both temperatures ±2 °C | 100% | 42% |
| Stuck sensor, one city | 0% | 91% |
| Level of demand ±5% | 3% | 35% |
| Level of demand ±10% | 3% | 0% |

Performance alone would miss many faults. It is the only one that can see an error present in both temperatures.

## The detectors

They are pure functions in [drift.py](../../src/elec_mlops/drift.py). Each gives `ok`, `warning`, `alert` or `unknown`, with a reason. The [JSON format](../drift-report.md) is described apart.

### Data drift

**Temperature.** The raw files hold two values per city: the forecast made two days ahead, which feeds the model, and the latest one. The latest one is for monitoring only.

The plan said that their gap does not depend on the season. **That is only half true.** Checked on 2024 and 2025:

| Mean gap | Winter | Summer |
|---|---|---|
| France | -0.5 to -0.8 °C | -0.3 °C |
| Marseille | -1.6 to -2.2 °C | -0.4 to +0.4 °C |
| Nantes | -1.2 to -1.7 °C | -0.5 to +0.3 °C |

This study was run once and has no command.

So each city is compared with its own last 28 days, over 1 day for large faults and 7 days for small ones. Days in alert stay out of this reference. Otherwise a lasting fault would become normal after a few weeks.

A stuck sensor repeats one value. In 2025, a value was never the same for more than 9 hours in a row, so 13 hours give an alert.

**Demand.** It is compared in the same way with RTE's own forecast, which already follows the season and the weather. RTE's forecast is never an input of the model.

### Performance drift

A cold week always has larger errors, so a fixed limit would report winter as drift. MAE and bias of the last 3 and 14 days are compared with the backtest **on similar days**:

| Group | Days in 2025 | Usual MAE |
|---|---|---|
| Holidays, the days next to them, and 22 December to 2 January | 39 | 1,418 MW |
| Below 5 °C | 41 | 1,252 MW |
| 5 to 10 °C | 56 | 1,110 MW |
| 10 to 20 °C | 163 | 759 MW |
| 20 °C and more | 66 | 988 MW |

**Only one year can serve as a reference.** Temperature forecasts start on 20 January 2024, so a model needs most of 2024 to learn. The choices that follow from it:

- Five groups only. With one year, a group for each month and temperature would hold a few days.
- The season has no group of its own. It is seen through temperature and holidays.
- While choosing the limits, each month of 2025 was judged against the eleven others, never against itself.
- The models of early 2025 had seen less than a year of data and made larger errors. This makes the detector less sensitive in winter.

With fewer than 14 scored days in the last 28, the state is `unknown`, not `ok`.

### Data status

RTE replaces `real_time` values by `consolidated`, then `final` ones. This is reported as information, never as drift. Demand is only compared between days of the same status, so it is `unknown` for 14 days after a change.

The files hold two changes: 1 January 2026 (`final` to `consolidated`) and 1 November 2026 (`consolidated` to `real_time`). That is why demand is `unknown` on 28 days of 2026. The second one matters: the gap with RTE's forecast fell from +1.2% in October to -0.3% on average, and gave no alert.

Others were **simulated**: 33 dates a year, with real-time demand equal, 1% lower or 2% lower. The sizes are an assumption.

| Alerts in 99 simulated changes | Demand | Performance |
|---|---|---|
| 2025 | 0 | 4 |
| 2026 | 0 | 0 |

So a status change can still move the performance detector.

## How the limits were chosen

```powershell
.venv\Scripts\python -m elec_mlops drift-tune
```

Each change is divided by its usual size in 2025. The limit is the lowest one that keeps 2025, without faults, at 3 alerts and 12 warnings a year for each part. The added faults were not used to choose it. CI computes the limits again and compares them with [the file](../../src/elec_mlops/drift_limits.json).

## What the model does with a fault

Faults go into the raw values, before the features. The weekly training and its refresh rules are then replayed on the wrong data.

- **A demand error is absorbed slowly, not in a few days.** The model mixes demand from 2 to 14 days before. In one example, demand 10% too high from 11 June 2025, the bias went from -5,600 MW on the first day to about -2,400 MW in the second week, and did not disappear within 28 days.
- **The refresh rules of phase 2 react too.** With ±4 °C they refused 33 new models, with ±10% of demand 13. In normal 2026 weeks they refused none.
- A refusal keeps the old model, which still receives the wrong inputs. It limits the damage and repairs nothing.

## Weak points

- **A small demand error (2%) is mostly missed**, and more often on 2026 (74%) than on 2025 (38%).
- **An error in both temperatures is invisible to the data detector.** Only the performance shows it, late or never.
- **RTE's forecast is assumed to stay right** when demand is wrong. If it follows the same error, only the performance detector remains: it missed 35% of the ±5% faults.
- **Only sudden faults were tried.** A slow one could enter the reference before it is seen.
- **In the 14 days after a status change, demand is not watched.** Performance still is.
- **The live performance is not proven.** No live day has a known error yet. 14 are needed.
- The errors of the live forecasts are computed by a small function that phase 5 can replace: `build` in [drift_report.py](../../src/elec_mlops/drift_report.py) takes any table of daily MAE and bias.
- **No workflow runs the command yet.** Phase 7 will.
