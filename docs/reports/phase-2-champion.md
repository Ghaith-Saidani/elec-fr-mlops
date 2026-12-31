# Phase 2 report: champion and challengers

31 December 2026.

## Result

A new model now has to earn its place. Every week, each recipe gives a new version, written rules accept or refuse it, and every decision is logged. **The first challenger, boosted trees, loses clearly and is refused.**

| Last 365 days, to 30 December 2026 | Champion (ridge) | Challenger (trees) | Limit |
|---|---|---|---|
| MAE | 954 MW | **1,386 MW** | 925 MW |
| MAE, 20 cold days | 1,778 MW | **2,517 MW** | 1,867 MW |
| MAE, 11 holidays | 1,372 MW | **1,819 MW** | 1,509 MW |

All numbers in this report are **replays of past days, not live results**, except where it says live.

```powershell
.venv\Scripts\python -m elec_mlops compare --last-day 2026-12-30
```

## Our backtest

The one of `elec_fr` only knows a midnight cutoff. In ours, each recipe declares its own. Before each forecast, every demand value after the cutoff is removed. A recipe that looks too far gets an empty value, not the future.

For the ridge, every hour of 2025 and 2026 equals the one of `elec_fr` within 0.000001 MW, with a new training every day and every week. CI checks the four cases.

The leakage test changes all demand after the cutoff to an absurd value, and checks that nothing moves. A small recipe that cheats by one hour makes it fail, so the test can fail.

[Adding a recipe](../adding-a-recipe.md) explains the interface and the tests that every recipe must pass. No noon model is included.

## The rules

They are in [promotion.py](../../src/elec_mlops/promotion.py). Every limit was chosen on 2025 alone.

### Promotion: another recipe

| Rule | Limit | Why, on 2025 |
|---|---|---|
| Better MAE | 3% less, about 30 MW | Ridges that are almost the same (other penalty, one feature less) differ by up to 1% by chance. For the ridge without its Christmas feature, chance alone gives 2.6% |
| Cold days (below 5 °C) | At most 5% worse | Near-identical ridges stay under 3% on the 49 cold days of 2025 |
| Holidays | At most 10% worse | Wider, because 11 days are few: near-identical ridges reach 5% |
| Enough cold days | 10 | With 5 days, a harmless change breaks the 5% limit in up to 13% of random draws. With 10 days, 6% |
| Enough holidays | 8 | With 8 days, a model four weeks old, on the same recipe, breaks 10% in 1% of draws |
| Enough hours | 95% of a year | A recipe that often gives no forecast must not win on the easy hours |

"By chance" means a bootstrap: the days of 2025 are drawn again at random 2,000 to 4,000 times, and the range that holds 90% of the results is kept. These studies were run once and are not in the repository. The replays of whole years below have a command.

A mild winter with fewer than 10 cold days refuses every promotion. This is on purpose: such a year cannot show how a model behaves in the cold.

### Refresh: the same recipe on newer data

A weekly training has the same backtest as the champion, so the margin would refuse it for ever. The champion would then age: a model four weeks old costs 23 to 26 MW. A refresh therefore has its own checks, and its own name in the log:

| Check | Limit | On 2025 |
|---|---|---|
| Trained on newer data | At least one day | |
| Not fewer training hours | The champion's | |
| Forecasts of the last 28 days stay close to the champion's | 300 MW on average, or 800 MW if the champion is more than a week older | Largest normal change: 239 MW after a week, 760 MW after half a year |
| Training every week was not worse than keeping one model, over 28 days | 5% | Worst case: +1.9% |

The third check compares two forecasts and measures no error, because both models saw those days. The fourth uses older models that did not see them. **A stored model is never scored on days it was trained on.**

## What the rules do on 2026

2026 played no part in the choices.

- **Refresh: 52 of 52 weeks accepted.** The largest change is 203 MW, and the worst loss +1.5%.
- **Trees: refused** on the margin, cold days and holidays.
- **In the other direction, the ridge replaces the trees.** So a clearly better recipe does pass.

Other ridges, against the champion's recipe (run once):

| Challenger | MAE | Cold days | Holidays | Refused for |
|---|---|---|---|---|
| Trained every day | -0.7% | +0.5% | +0.1% | Margin |
| Penalty 0.1 | -0.2% | -0.3% | 0.0% | Margin |
| Without the Christmas feature | +2.2% | +7.4% | +6.2% | Margin, cold days |
| Without the holidays | +14.1% | -4.1% | +189.8% | Margin, holidays |
| Without the weather | +90.6% | +155.5% | +75.1% | All three |

No challenger available here beats the ridge, so **no real promotion has happened**. The acceptance is proven by tests and by the trees-to-ridge replay only.

### What the refresh checks miss

Demand of the last days was damaged on purpose, in 44 weeks of 2025:

| Damage | Weeks where the 300 MW limit catches it |
|---|---|
| One day multiplied by 1,000 (wrong unit) | 100% |
| Two days halved | 75% |
| One day at zero | 66% |
| One day halved | 23% |
| A week 10% too high | 18% |

So it stops large faults, not small ones. Finding those is the work of phase 6.

## The decision log

`decisions.jsonl`, on the `state` branch, has one line for each decision, refusals included: date, versions, scores, limits, data commit, and the result of every rule. `state-push` refuses to save if an existing line of this file, or of a live forecast, was changed or removed.

The very first champion is not in it: version 1 was chosen in phase 1 because nothing else existed.

## Rollback

```powershell
gh workflow run rollback.yml -f action=rollback -f reason="forecasts too low"
```

The alias goes back to the previous champion, read from the log. A second rollback goes one step further back.

**The next weekly run must not undo it.** It trains the same recipe again, and the refresh would normally accept it. So a rollback also stops automatic changes. The weekly job still trains and judges, but refuses with the reason of the rollback, until a person runs `release`. A fixed delay was the other option. It was not chosen, because time alone does not repair the cause.

The price is a champion that ages if the release is forgotten.

## Live forecasts

Every day at 12:37 in Paris, the champion forecasts tomorrow. The result goes to `live/YYYY-MM.csv` on the `state` branch, with the model version, cutoff, creation time and origin of the data. There is no option to choose another day, so a missed day cannot be filled later.

**Data.** The files of elec-fr-platform come first. The same hours are read from éco2mix and Open-Meteo, for two uses: to check the files, and to fill hours they do not have yet. The job stops if more than 5% of the hours differ. On 31 December, all 744 hours of measured demand in December agreed. Of 768 temperatures, 3 differed: the last hours of tomorrow, which Open-Meteo had revised since the files were written.

**Check against elec-fr-platform.** For 1 January 2027, our forecast is 18 MW away on average from the one that project published, and 54 MW at most. The cause is the rounding of temperatures described in the [phase 0 report](phase-0-foundations.md). With exact temperatures the largest difference is 0.5 MW, which is its rounding to whole numbers.

## Workflows

| Workflow | When | Writes |
|---|---|---|
| [Weekly training](../../.github/workflows/weekly-training.yml) | Mondays, 10:43 in Paris | Versions and decisions |
| [Daily forecast](../../.github/workflows/daily-forecast.yml) | 12:37 in Paris | Live forecasts |
| [Rollback](../../.github/workflows/rollback.yml) | By hand | One decision |

All three share one queue. By default GitHub keeps a single waiting run and cancels the others, so `queue: max` is set.

## First real runs

31 December 2026, started by hand from `main`, one right after the other. The second and third waited for the first, as intended.

| Run | Result | Effect on `state`, checked afterwards |
|---|---|---|
| [Weekly](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52882914452) | Success | Versions 2 (ridge) and 3 (trees), and two refusals in the log. Version 1 stays champion |
| [Daily](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52882929301) | Success | 24 hours stored for 1 January 2027: the first live forecast |
| [Rollback](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52882944600) | Refused: "No previous champion before version 1" | Nothing written |

The refresh was refused because no newer data existed: version 1 was already trained up to 30 December.

**Not proven yet: a successful rollback on the real state.** It needs a second champion, so it must wait for the first accepted refresh. CI does the whole sequence on the real data, but in a temporary repository: two weekly runs, a refresh, a rollback.

## Known limits

- **The state grows faster.** A trees model takes 266 KB, against 56 KB for the ridge. With both, about 17 MB a year. This is an estimate.
- **Few cold days.** 20 in the last year. The result on cold days is fragile.
- **The rules do not measure chance.** A fixed margin of 3% is simple to read, but it is not a statistical test.
- **RTE's forecast is often empty** in the live files, when it is not published yet at the time of the run.
