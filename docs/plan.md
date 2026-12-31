# Plan

Approved on 31 December 2026. One pull request and one working session per phase.

| Phase | Content | Done when |
|---|---|---|
| 0. Foundations | Repository, CI, pinned `elec_fr`, data loader, holidays | CI reproduces 977 MW (2025) and 941 MW (2026) within 1 MW from a pinned data commit |
| 1. Tracking | MLflow, weekly training, registry | A logged run can be trained again from its data and code versions, with identical forecasts |
| 2. Champion / challenger | Backtest with a cutoff per model, decision log, rollback, interface for the noon model, daily live forecasts. Promotion rules in one small module | The rule tests pass, a bad challenger is refused with a reason, one command rolls back |
| 3. Serving | FastAPI, Docker image with the champion inside | The API gives the same forecast as the backtest, and bad input gets a clear 422 error |
| 4. Kubernetes | kind, probes, limits, two replicas | CI deploys, updates without a failed request, then rolls back to the old version |
| 5. Monitoring | Prometheus, Grafana, both as code. Live MAE and bias in one small module | A new cluster shows filled dashboards without any manual step |
| 6. Drift | Data, performance and data-status detectors, injected faults | Thresholds are committed before the 2026 run. Delay, missed faults and false alarms a month are reported |
| 7. Alerts and status page | GitHub issues, GitHub Pages | A test problem opens one issue, a second run adds none, and recovery closes it |
| 8. README | English and French | Every number can be traced to a command |

The noon-cutoff model is written by Ghaith, any time after phase 2. Its interface is ready: [adding a recipe](adding-a-recipe.md).

## Status

| Phase | Status |
|---|---|
| [0. Foundations](reports/phase-0-foundations.md) | Built |
| [1. Tracking](reports/phase-1-tracking.md) | Built |
| [2. Champion / challenger](reports/phase-2-champion.md) | Built. A rollback on the real state needs a second champion, so it waits for the first refresh |
| [3. Serving](reports/phase-3-serving.md) | Built. The image is not published |
| [4. Kubernetes](reports/phase-4-kubernetes.md) | Built. The second version of the test was never champion |
| [5. Monitoring](reports/phase-5-monitoring.md) | Built. The error panels wait for the first scored live day |
| [6. Drift](reports/phase-6-drift.md) | Built. Live performance is `unknown` until 14 live days are scored |
| [7. Alerts and status page](reports/phase-7-alerts.md) | Built. No live error to show before the demand of 1 January 2027 is known |
| 8. README | Built, in [English](../README.md) and [French](../README.fr.md). [Where each number comes from](numbers.md) |

## Decisions

- **MLflow in a SQLite file, on a `state` branch of this repository.** No account, no secret, and anyone can open it locally. The price: no public interface, and one writer at a time. DagsHub needs a token, and its price page gives two different run limits. Databricks Free Edition is non-commercial and stops when its quota is used. MLflow's plain-file store is about to be deprecated.
- **A champion is a fixed trained model, not a recipe.** elec-fr-platform trains again every day. Keeping a model 7 days costs little: 981 MW instead of 977 on 2025, 949 instead of 941 on 2026. So challengers are trained weekly.
- **Promotion looks at the last 365 days.** 2026 has 11 holidays and only 19 cold days, so a window of a few weeks often has none.
- **The backtest is ours.** The one of `elec_fr` has the midnight cutoff built in, and the noon model needs another. Ours removes everything after the cutoff before each forecast, and gives the same values as `elec_fr` for the ridge.
- **Same recipe, newer data: a refresh, not a promotion.** Both have the same backtest, so a margin would refuse it for ever and the champion would age. A refresh has its own checks and its own name in the log.
- **Only recipes are scored, never a stored model.** A stored model has seen the days it would be judged on.
- **After a rollback, nothing changes until a person releases it.** Otherwise the next weekly run would refresh the same recipe and undo the rollback. The price is an older champion: about 25 MW after four weeks.
- **The live job uses the published files, and the API to check and complete them.** So a forecast can be made again from a data commit when no hour came from the API.
- **A noon model needs its own data call.** elec-fr-platform publishes in the morning, so its files cannot hold the demand up to noon. A job after noon will read éco2mix with the code of `elec_fr`.
- **Drift is measured without a seasonal reference where possible.** The raw files hold two temperature forecasts for each hour. For France as a whole, their gap changes little with the season, but in Marseille and Nantes it does. So each city is compared with its own last 28 days. Errors are compared with the backtest in similar weather.
- **Status changes must be simulated.** All of 2025 is `final`, and 2026 changes only once, on 1 November.
- **One image per champion**, so a rollback is a normal Kubernetes rollback.

## Not built, on purpose

- **Evidently:** its general tests would tend to report seasons as drift.
- **Alertmanager and Pushgateway:** GitHub issues are enough, and the live error is a public file that Prometheus reads.
- **Helm and autoscaling:** plain Kubernetes files are easier to read at this size.

## Limits checked on 31 December 2026

| Service | Limit | Consequence |
|---|---|---|
| [GitHub Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions) | Standard runners are free for public repositories | The repository must stay public |
| [GitHub schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) | Can be late or dropped, and stop after 60 days without activity | A missed live forecast stays missing |
| [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) | 1 GB for the site | Not a concern |
