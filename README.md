# elec-fr-mlops

[![CI](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml)

The full life of a model, for 0 €: track, compare, promote, serve, monitor, alert and roll back. It adds an MLOps layer to [elec-fr-platform](https://github.com/Ghaith-Saidani/elec-fr-platform), which forecasts French electricity demand for the next day.

> **Work in progress.** Phases 0 and 1 of 8 are built: the published scores are reproduced from public files, and models are tracked, registered and can be trained again. See the [plan and decisions](docs/plan.md), and the reports of [phase 0](docs/reports/phase-0-foundations.md) and [phase 1](docs/reports/phase-1-tracking.md).

## Run it

You need Python 3.12 and Git (PowerShell commands):

```powershell
git clone https://github.com/Ghaith-Saidani/elec-fr-mlops.git
cd elec-fr-mlops
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest -n auto
.venv\Scripts\python -m elec_mlops reproduce --year 2026
```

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

## Data and licences

- Electricity: éco2mix, RTE, published by [ODRÉ](https://odre.opendatasoft.com/), [Licence Ouverte 2.0](https://www.data.gouv.fr/pages/legal/licences/etalab-2-0).
- Weather data by [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Code: [MIT](LICENSE).
