# Running the project

Every command is for PowerShell, from the root of the repository. The first steps are in the [README](../README.md#run-it).

## Train and track

Train a model, then train it again from its record and compare every hour:

```powershell
.venv\Scripts\python -m elec_mlops train --data-commit eaf4f7107221ebbfd809f19a3a2ac05f6dc66bd0 --last-training-day 2026-12-27
.venv\Scripts\python -m elec_mlops retrain --version 1
```

This writes to the `state` folder, which Git ignores. To start from the models of the weekly job instead, once it has run, use `state-clone` first. It needs a `state` folder that does not exist yet:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
```

Open the MLflow interface, then go to <http://localhost:5000>:

```powershell
.venv\Scripts\python -m mlflow server --backend-store-uri sqlite:///state/mlflow.db --artifacts-destination state/artifacts
```

## Champion and challengers

Every Monday, a version of each recipe is trained and [the rules](../src/elec_mlops/promotion.py) decide. Every day, the champion forecasts tomorrow. The results are on the [`state` branch](https://github.com/Ghaith-Saidani/elec-fr-mlops/tree/state): `decisions.jsonl` and `live/`.

Apply the rules to past years. These are replays, not live results:

```powershell
.venv\Scripts\python -m elec_mlops compare --last-day 2026-12-28
.venv\Scripts\python -m elec_mlops refreshes --year 2026
```

Try the weekly and daily jobs on your own copy of the state. Nothing is pushed:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops latest
.venv\Scripts\python -m elec_mlops weekly --data-commit <data_commit> --last-training-day <last_training_day>
.venv\Scripts\python -m elec_mlops live
.venv\Scripts\python -m elec_mlops status
```

Return to the previous champion with one command. The first line works on your copy, the second on the real state:

```powershell
.venv\Scripts\python -m elec_mlops rollback --reason "forecasts too low"
gh workflow run rollback.yml -f action=rollback -f reason="forecasts too low"
```

After a rollback, the weekly job changes nothing until `release` is used in the same way.

To add a model, read [adding a recipe](adding-a-recipe.md).

## Serve the champion

You also need Docker. `export` writes the champion to the folder `bundle`, which must not exist yet, and prints the name of the image:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops export
docker build -t elec-fr-demand-api:v1 .
docker run --rm --read-only -p 8000:8000 elec-fr-demand-api:v1
```

In another window, ask for the example of the bundle, then open <http://localhost:8000/docs>:

```powershell
$example = (Get-Content bundle\check.json -Raw | ConvertFrom-Json).request | ConvertTo-Json -Depth 4
(Invoke-RestMethod http://localhost:8000/predict -Method Post -Body $example).forecast
```

The [phase 3 report](reports/phase-3-serving.md) says what is refused and why.

## Run it in Kubernetes

You also need `kubectl`, which comes with Docker Desktop, and [kind](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0) v0.33.0, in the `PATH` or as `.tools\kind.exe`. The cluster runs in Docker on your computer, with its own settings file in `.cache`. Your other clusters are not touched.

With the folders `state` and `bundle` of the section above:

```powershell
.venv\Scripts\python -m elec_mlops cluster create
.venv\Scripts\python -m elec_mlops cluster deploy
.venv\Scripts\python -m elec_mlops cluster smoke
.venv\Scripts\python -m elec_mlops cluster status
```

The API answers at <http://127.0.0.1:30080/docs>. `status` fails if the version that answers is not the champion.

Add Prometheus and Grafana, then open <http://127.0.0.1:30030>. With `--check bundle`, it also sends requests and checks that every panel has a value:

```powershell
.venv\Scripts\python -m elec_mlops cluster monitoring
```

Return to the image before the last update, and delete the cluster:

```powershell
.venv\Scripts\python -m elec_mlops cluster rollback
.venv\Scripts\python -m elec_mlops cluster delete
```

The [phase 4 report](reports/phase-4-kubernetes.md) gives the full rollback procedure: the state first, then the cluster.

## Drift

Three detectors check the newest public data, the live errors and the status of the data. The result is a [small JSON file](drift-report.md). Nothing is pushed:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops drift
```

Measure the detectors on a past year with faults added on purpose, and choose their limits again on 2025. These are replays, not live results:

```powershell
.venv\Scripts\python -m elec_mlops drift-evaluate --year 2026
.venv\Scripts\python -m elec_mlops drift-tune
```

Delays, missed faults and false alarms are in the [phase 6 report](reports/phase-6-drift.md).

## Alerts and status page

Every day, [a workflow](../.github/workflows/alerts.yml) looks for drift, missing live forecasts, failed or late jobs and old data. It opens one GitHub issue per problem, closes it when the problem is over, and publishes the status page. The rules are in the [phase 7 report](reports/phase-7-alerts.md).

Show the whole cycle with a test problem that means nothing. The first command opens an issue, the second closes it:

```powershell
gh workflow run alerts.yml -f test_problem=true
gh workflow run alerts.yml
```

Do the same checks on your computer and make the page in the folder `site`. No issue is changed:

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops drift
.venv\Scripts\python -m elec_mlops check
.venv\Scripts\python -m elec_mlops alert --dry-run
```
