# elec-fr-mlops

**English** · [Français](README.fr.md)

The full life of a machine learning model, for 0 €: track, compare, promote, serve, watch, alert and roll back. The model forecasts French electricity demand for the next day. It comes from [elec-fr-platform](https://github.com/Ghaith-Saidani/elec-fr-platform), and this project adds the MLOps layer.

[![CI](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml)

> **Live status page:** [ghaith-saidani.github.io/elec-fr-mlops](https://ghaith-saidani.github.io/elec-fr-mlops/). Current model, live error, drift, and the last decisions with their reasons. Made again every day.

## How it works

```mermaid
flowchart TB
    DATA[(Public data of elec-fr-platform<br>read at an exact commit)] --> TRAIN[Weekly training<br>champion recipe and challenger]
    TRAIN --> RULES{Written rules<br>on a year of replay}
    RULES -->|accepted| CHAMP[Champion]
    RULES -->|refused, with a reason| LOG[(state branch<br>MLflow, decisions, forecasts)]
    CHAMP --> LOG
    CHAMP --> LIVE[Daily live forecast]
    CHAMP --> API[FastAPI image<br>Kubernetes, 2 replicas]
    LIVE --> LOG
    LOG --> WATCH[Daily checks<br>live error, drift, jobs]
    DATA --> WATCH
    WATCH --> ISSUES[GitHub issues]
    WATCH --> PAGE[Status page]
    PAGE --> GRAFANA[Prometheus and Grafana]
    API --> GRAFANA
    ROLL[Rollback, one command] --> CHAMP
```

- **Track.** Each training records its data, its code and its result in MLflow. Any version can be trained again from this record, with identical forecasts.
- **Compare.** Every Monday, a challenger must beat the champion by 3% over a year, without a serious loss on cold days or holidays. Every decision is logged, refusals included.
- **Serve.** The champion is inside a Docker image. Two replicas answer in a local Kubernetes cluster.
- **Watch.** Prometheus and Grafana show the traffic of each replica and the live error. Every day, three detectors separate wrong inputs, larger errors and corrected data. One problem opens one GitHub issue, which closes when the problem is over.

## Results

Everything in this section is a **replay of past days or a test, not live results**. Limits were chosen on 2025, and 2026 was kept for the results.

| Question | Answer |
|---|---|
| Does a challenger win? | **No.** Boosted trees make 1,386 MW of error against 954 MW for the champion, over the last 365 days. They are refused |
| Does the API change the forecast? | No. 17,448 hours of 2025 and 2026 equal the backtest |
| Does an update of the cluster lose requests? | No. 0 of 528 failed during the update, and 0 of 436 during the rollback |
| How fast is a stuck sensor found? | In 1 day, in all 33 trials |
| How fast is a temperature 2 °C wrong everywhere found? | In 1 day typically, 2 at worst |
| How many false alarms? | 4 in 364 days, or 0.33 a month |
| What is missed? | **A demand 2% wrong is missed 3 times out of 4** |

### What is not proven yet

- **No live error is known.** The first live forecast is for 1 January 2027.
- **No model was ever promoted**, because no challenger was better. The tests show that a better one would pass.
- **A rollback of the real champion.** There is only one champion so far. The rollback is tested in CI, on the real data.

## Technology choices

| Need | Choice | Why |
|---|---|---|
| Tracking and registry | MLflow, in a SQLite file on a Git branch | No account and no secret. The price: no shared server, and one writer at a time |
| Model files | skops | Unlike pickle, loading a file cannot run unknown code |
| Decisions | Rules in one small Python module | Easy to read and to test |
| Serving | FastAPI, one Docker image per champion | A rollback is a normal Kubernetes rollback |
| Cluster | kind, plain Kubernetes files | Free, and the same on Windows and in CI |
| Monitoring | Prometheus and Grafana, dashboards as files | A new cluster shows them without a manual step |
| Schedules, alerts and page | GitHub Actions, Issues and Pages | Free, without a server |
| Drift | Own detectors | General tools tend to report seasons as drift |

## Run it

You need Python 3.12 and Git (PowerShell commands):

```powershell
git clone https://github.com/Ghaith-Saidani/elec-fr-mlops.git
cd elec-fr-mlops
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest -n auto -m "not replay"
.venv\Scripts\python -m elec_mlops compare --last-day 2026-12-30
```

The last command replays a year and applies the promotion rules. [Running the project](docs/running.md) has all the rest: MLflow, the API, the cluster, drift, alerts and the rollback.

## Tests and CI

Every pull request runs, on real public data:

- unit tests on Linux and Windows, and a check that no recipe sees the future;
- two weeks of training, a refresh and a rollback, saved in a temporary repository;
- a model trained on one system and trained again on the other;
- the API against the backtest, for each day of two years;
- a new Kubernetes cluster: update, rollback and broken image, while clients keep asking;
- every panel of the dashboards, asked through Grafana.

## Limits

- **The model itself is not new.** Features and models come from elec-fr-platform. This project is about what happens around them.
- **The cluster and Grafana are a demonstration.** They run on one computer or in CI. Only the status page is public.
- **Nothing deploys a new champion to the cluster by itself.** It takes two commands.
- **GitHub's scheduler gives no guarantee.** A missed live forecast stays missing.
- **Little history.** The last year has 20 cold days and 11 holidays, and the drift reference rests on 2025 alone.

## Cost: 0 €

No paid service and no bank card. These are the free limits that shaped the project:

| Service | Limit | Answer |
|---|---|---|
| GitHub Actions | Free for public repositories only | The repository stays public |
| GitHub Actions | Schedules stop after 60 days without activity | Switched on again by hand |
| Hosted MLflow | Needs an account and a token, with quotas | A file on a branch: 4.6 MB for 52 weekly versions |
| Kubernetes | No free cluster was used | kind, on a computer or in CI |

## Read more

- [Plan, status and design decisions](docs/plan.md)
- [Where each number comes from](docs/numbers.md)
- [Running the project](docs/running.md) · [Adding a model](docs/adding-a-recipe.md) · [Format of the drift report](docs/drift-report.md)
- Phase reports: [0, foundations](docs/reports/phase-0-foundations.md) · [1, tracking](docs/reports/phase-1-tracking.md) · [2, champion](docs/reports/phase-2-champion.md) · [3, serving](docs/reports/phase-3-serving.md) · [4, Kubernetes](docs/reports/phase-4-kubernetes.md) · [5, monitoring](docs/reports/phase-5-monitoring.md) · [6, drift](docs/reports/phase-6-drift.md) · [7, alerts](docs/reports/phase-7-alerts.md)

## Data and licences

- Electricity: éco2mix, RTE, published by [ODRÉ](https://odre.opendatasoft.com/), [Licence Ouverte 2.0](https://www.data.gouv.fr/pages/legal/licences/etalab-2-0).
- Weather data by [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Its free API is for non-commercial use.
- The data is transformed: hourly averages, and a national temperature.
- Code: [MIT](LICENSE).
