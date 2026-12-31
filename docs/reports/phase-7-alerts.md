# Phase 7 report: alerts and status page

31 December 2026.

## Result

Once a day, a workflow looks for problems, opens one GitHub issue per problem, closes it when the problem is over, and publishes a [status page](https://ghaith-saidani.github.io/elec-fr-mlops/) in English and [French](https://ghaith-saidani.github.io/elec-fr-mlops/fr/).

**No live error is known yet.** The first live forecast is for 1 January 2027. The page says so instead of showing a number.

## The live error

[live_score.py](../../src/elec_mlops/live_score.py) compares the stored forecasts with the measured demand. It takes tables and returns tables, with no file and no network, so the drift report, the status page and the monitoring show the same numbers.

```python
from elec_mlops import live, live_score, train

scored = live_score.scored_hours(live.read(state_folder), train.load(data_commit))
live_score.by_day(scored)  # one row per day in Paris
live_score.rolling(scored, 7)  # last 7 calendar days, one row per scored day
```

| Column | Meaning |
|---|---|
| `mae`, `bias` | Our error in MW. Bias is forecast minus demand: positive means too high |
| `hours`, `days` | What was scored. `days` exists only in the windows |
| `rte_mae`, `rte_bias`, `rte_hours` | RTE's forecast, on the live hours for which it exists |
| `mae_same_hours`, `bias_same_hours` | Ours on exactly those hours. Compare these with RTE, not `mae` |
| `data_status` | `real_time`, `consolidated`, `final`, or `mixed` |

- **An hour without a measured demand is not scored.** It never counts as zero. Without any scored hour, the tables are empty.
- **A past score can change.** RTE replaces real-time demand by consolidated demand, about 1 GW higher. The same forecast then gets another error, so each score states its status.
- **RTE's forecast is read from the measured data**, because it is often not published yet when ours is stored.
- **A window counts calendar days.** A missed day is not replaced by an older one.
- The drift report only uses days with at least 20 scored hours, as before.

## The alerts

| Key | Problem | How it is judged |
|---|---|---|
| `data-drift`, `performance-drift` | The detector is in `alert` | [Drift report](../drift-report.md) |
| `live-forecast` | No forecast was stored for today | Today's forecast is stored yesterday or never, so it is lost for good |
| `daily-job`, `weekly-job` | The last finished run failed, or the last success is older than 36 hours or 8 days | History of runs on `main` |
| `stale-data` | The last complete day of public data is more than 3 days old | Drift report |
| `drift-check` | The drift command failed twice | Its file is missing |

The third detector, the status of the data, is only information and never opens an issue.

Nothing depends on the time at which the job was planned, because GitHub can start it hours late.

### Rules

They are in one function, [`plan`](../../src/elec_mlops/alerts.py): checks and existing issues in, actions out.

- **One issue per problem.** The first line of the issue holds a hidden key, such as `<!-- elec-mlops-alert key=data-drift -->`. The title can be changed.
- **Only issues written by `github-actions[bot]` count.** GitHub sets the author, so a stranger who copies the hidden key changes nothing.
- **Closed after two good checks at least 20 hours apart.** A problem that comes and goes every day keeps one open issue instead of opening and closing it daily. The price: an issue stays open one day longer than the problem. The first good check is written in the hidden line, without a comment.
- **Back within 7 days: the same issue is opened again**, with a comment. Later, it is a new issue.
- **Closed by hand while the problem remains: 7 quiet days**, then the issue is opened again. If the problem really ended in between and came back, it is opened again at once.
- **`unknown` changes nothing.** It opens no issue and closes none.
- **A warning is not an alert.** It opens no issue, and it ends one.
- Text from the data is escaped, so it can neither notify a person nor add a hidden key.

### Try it

```powershell
gh workflow run alerts.yml -f test_problem=true
gh workflow run alerts.yml
```

The first command opens an issue named "TEST: nothing is broken". Run it twice: the second adds nothing. A normal run closes it at once, without the wait of 20 hours. A forgotten test problem therefore ends with the next daily run. It never appears on the status page.

On your own copy, without changing any issue:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops drift
.venv\Scripts\python -m elec_mlops check
.venv\Scripts\python -m elec_mlops alert --dry-run
```

`check` also writes the page to the folder `site`.

## The status page

- **Out of date after 36 hours.** The page always shows this limit. A script of one line also shows a warning once it has passed. If the workflow stops, nobody updates the page, so the browser must be the one to notice.
- **Live results and replays never share a section.** Each section is marked LIVE or REPLAY. The errors in the promotion decisions are replays.
- **Below 14 scored days**, the live error is shown with the words "too few to judge the model".
- Every text is escaped by the one function that writes tags, and the browser is told to run no other script and to load nothing from elsewhere.
- Each state has a symbol and a word. The colour only repeats them.
- Reasons in the log are in English on both pages.

## The workflow

[alerts.yml](../../.github/workflows/alerts.yml) runs at 15:17 in Paris, after the daily forecast of 12:37. Three jobs, each with only what it needs:

| Job | Can write | Does |
|---|---|---|
| `check` | Nothing | Reads the data, the state and the past runs. Makes the page |
| `issues` | Issues | Applies the rules |
| `page` | GitHub Pages | Publishes |

The token is the one GitHub gives to each job. There is no other secret.

## First real runs

31 December 2026, started by hand from `main`. The third run was started while the second was still running, and waited for it.

| Run | Test problem | Effect, checked afterwards |
|---|---|---|
| [1](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52893279472) | Yes | Opened [issue 11](https://github.com/Ghaith-Saidani/elec-fr-mlops/issues/11). Published the page |
| [2](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52893573898) | Yes | "Nothing to do": still one issue |
| [3](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/runs/52893594191) | No | Closed issue 11, with a comment |

No real problem was found. `performance-drift` was `unknown`, and rightly opened nothing.

**Not proven on GitHub yet**, only by tests: a start by the schedule, an issue for a real problem, the wait of 20 hours, an issue opened again, the 7 quiet days, and a page with a live error.

## Known limits

- **Nothing here reports that the alerts themselves stopped.** GitHub sends an email when a scheduled run fails, but not when it never starts. The page then becomes out of date, which a visitor sees.
- **An alert comes after the loss.** A missed forecast cannot be made later. The issue says that it happened.
- **About one false drift alert every three months** is expected, from the 2026 replay of [phase 6](phase-6-drift.md).
- A run that fails for a short network problem can open an issue. It closes after two good days.
