# elec-fr-mlops

[![CI](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml)

The full life of a model, for 0 €: track, compare, promote, serve, monitor, alert and roll back. It adds an MLOps layer to [elec-fr-platform](https://github.com/Ghaith-Saidani/elec-fr-platform), which forecasts French electricity demand for the next day.

> **Work in progress.** Phase 0 of 8 is built: the published scores are reproduced from public files. See the [plan and decisions](docs/plan.md) and the [phase 0 report](docs/reports/phase-0-foundations.md).

## Run it

You need Python 3.12 and Git (PowerShell commands):

```powershell
git clone https://github.com/Ghaith-Saidani/elec-fr-mlops.git
cd elec-fr-mlops
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\pytest
.venv\Scripts\python -m elec_mlops reproduce --year 2026
```

## Data and licences

- Electricity: éco2mix, RTE, published by [ODRÉ](https://odre.opendatasoft.com/), [Licence Ouverte 2.0](https://www.data.gouv.fr/pages/legal/licences/etalab-2-0).
- Weather data by [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Code: [MIT](LICENSE).
