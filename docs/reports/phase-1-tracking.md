# Phase 1 report: tracking

31 December 2026.

## Result

A registered model can be trained again from what its run recorded, with **identical forecasts**. CI checks it on 25,680 hours of public data:

| Trained on | Trained again on | Hours that differ | Largest difference |
|---|---|---|---|
| Linux | Linux | 0 | 0 |
| Windows | Windows | 0 | 0 |
| Linux | Windows | 22,266 | 0.0000000006 MW |
| Windows | Linux | 24,601 | 0.0000000007 MW |

```powershell
.venv\Scripts\python -m elec_mlops train --data-commit eaf4f7107221ebbfd809f19a3a2ac05f6dc66bd0 --last-training-day 2026-12-27
.venv\Scripts\python -m elec_mlops retrain --version 1
```

`retrain` fails if one hour differs by more than 0.000001 MW, because another system can round the last digits differently, as the table shows. On the same computer, the tests require a difference of exactly zero.

## What a run records

| What | Where |
|---|---|
| Data commit, last training day, number of training hours | Parameters |
| Commits of `elec_fr` and of this repository, versions of Python and of the packages that can change a forecast | Tags |
| Error over the last 28 days, and RTE's on the same hours | Metrics named `replay_28d_…` |
| The model | `model.skops`, the source of the registered version |

- `train` refuses a last training day without complete demand, and refuses code that is not committed.
- `retrain` refuses other package versions, and prints the `pip install` command that gives the recorded ones.
- The metrics are a **replay, not live results**. The new model saw these 28 days, so it cannot be judged on them. They judge the same recipe, trained once a week on what was known at the time.

For the run above, the replay gives 1,355 MW, against 1,039 MW for RTE. These 28 days include Christmas. It is one short window, not a comparison of the two over a year.

## Promotion

There is none yet. Version 1 gets the `champion` alias, with the tag `champion_reason: bootstrap: first version`, because later phases need a model to start from. No later version ever gets it from this code. The rules come in phase 2.

## The `state` branch

It holds `mlflow.db` and an `artifacts` folder. The [weekly job](../../.github/workflows/weekly-training.yml) runs on Mondays: clone, train, train again to check, push. A push is never forced, so a second writer is refused instead of overwriting the first.

**Addresses.** MLflow stores full paths by default, such as `C:/Users/…`. These break in another clone, and publish the name of the user. Here every address starts with `mlflow-artifacts:/`, which means "in the artifact folder of the server". The MLflow server understands it, and a short function does the same for our commands.

**Size**, measured by training and pushing 52 weekly versions for real, on the data of 2026:

| | After 1 week | After 52 weeks |
|---|---|---|
| Database | 1.04 MB | 1.32 MB |
| Models | 57 KB | 3 MB |
| Added to Git by the weekly push | 58 KB | 113 KB |
| Whole branch in Git, never compacted | 58 KB | 4.6 MB |
| Same, after `git gc` | not measured | 1.7 MB |

Git stores a compressed copy of the whole database each week, so each push is a little bigger than the last. At this rate, three years stay near 20 MB before compaction. This is an estimate. It is practical for one small model a week, not for many runs a day.

## Safe loading

Loading a pickle file can run any code. Models are saved with [skops](https://skops.readthedocs.io/) instead, which refuses every class outside a list. One class was added to that list: `elec_fr.model.HourlyRidge`. The tests check that a file with another class, and a pickle file, are both refused.

MLflow's own scikit-learn format was not used, because `HourlyRidge` is not a scikit-learn model. So `mlflow.sklearn.load_model` does not work on these versions: use `load_model` in `elec_mlops.train`.

## Not proven before the merge

- **The weekly job itself.** GitHub only runs a schedule, or a start by hand, once the file is on `main`. CI runs the same commands, but pushes to a temporary repository.
- **The right to push** to the `state` branch with the token of the job. The branch does not exist yet: the first run creates it.
- **The schedule over time.** GitHub can delay or drop a run, and stops schedules after 60 days without activity. Whether the weekly push counts as activity was not checked.

## First real run

The first start of the weekly job, on 31 December 2026, [failed](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52876486215) and saved nothing. The job wrote its log inside the repository, and `train` refuses to run when a file is not committed. The log now goes to the temporary folder of the job. CI had missed it because it did not write a log.

## Known limits

- Smart App Control, on the Windows PC used here, blocked `pytest.exe` once. `python -m pytest` and `python -m mlflow` worked.
- To train an old version again, the data commit must still exist on GitHub.
