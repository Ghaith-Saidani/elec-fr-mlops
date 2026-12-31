# Phase 3 report: serving

31 December 2026.

## Result

The champion now answers over HTTP, from an image that needs no database, no network and no MLflow. **Its forecasts are those of the backtest**: over every day of 2025 and 2026, 17,448 hours, the difference stays under 0.000001 MW.

```powershell
.venv\Scripts\python -m elec_mlops state-clone
.venv\Scripts\python -m elec_mlops export
docker build -t elec-fr-demand-api:v1 .
docker run --rm --read-only -p 8000:8000 elec-fr-demand-api:v1
```

| Check | Where |
|---|---|
| Every day of 2025 and 2026 through the API, against the backtest with the same model | CI, two `replay` jobs |
| Days of 23 and 25 hours, and the days around them, for the ridge, the trees and a small noon recipe | Unit tests, on Linux and Windows |
| The image of the real champion, without a network, with a read-only file system | CI, `image` job |
| The first live forecast, for 1 January 2027 | By hand, once: the 24 hours agree, 0.04 MW apart at most because the stored ones are rounded to 0.1 |

The replay uses one model for a whole year, trained just before it, because a service holds one model. It proves that the API adds no error. It is not a new score.

## The API

| Address | Answer |
|---|---|
| `POST /predict` | The forecast of each hour of a day, with model version, recipe and cutoff |
| `GET /health` | 200 when the process is alive. It says nothing about the model |
| `GET /ready` | 200 when a champion is loaded and forecasts correctly, with its version, `cutoff_hour` and `history_days`. Otherwise 503 with the reason |
| `GET /metrics` | Prometheus |
| `GET /docs` | Description of the API. The page loads its scripts from the internet |

A request has the target date, and every hour from 15 days before it to its end:

```json
{
  "target_date": "2027-01-01",
  "hours": [
    {"hour_utc": "2026-12-16T23:00:00Z", "demand_mw": 60000, "temperature_forecast_c": 8.1},
    {"hour_utc": "2026-12-31T22:00:00Z", "temperature_forecast_c": 5.2}
  ]
}
```

This one is cut short: a real one has 384 hours, or one more or less around a clock change. `bundle/check.json` holds a complete example under `request`. The service computes local dates, local hours and holidays itself.

The needed hours depend on the recipe, so nothing in the service is written for a midnight cutoff. The tests use it with a noon recipe too.

## What is refused

Every refusal is a 422 that names the field and says what to change. It never repeats the input or shows code. An answer lists ten errors at most.

| Input | Why |
|---|---|
| Missing, repeated or extra hours | The features would silently use other hours |
| **Demand after the cutoff** | See below |
| No demand for the last hour before the cutoff | The live job refuses it too |
| Demand outside 25,000 to 105,000 MW, temperature outside -30 to 50 °C | Limits of elec-fr-platform. They catch GW and kelvin |
| A time without a time zone, or not a full hour | It could mean two different hours |
| A date outside the holiday list, now 2024 to 2031, or whose 15 days before are outside | The model would take a holiday for a normal day |
| Text instead of a number, unknown fields, NaN | A typing mistake must not become an empty value |
| A forecast outside 25,000 to 105,000 MW | Same limit as the live job |

**Demand after the cutoff is refused, not ignored.** Whoever sends it believes that it counts, and would not notice that the forecast was made without it. The price: when the champion changes to a recipe with another cutoff, callers must read `cutoff_hour` in `/ready` and adapt.

**An unknown value is allowed**, written `null`. One alone takes the value of the hour before, as in the backtest. `unknown_values` counts them in the answer. If too many are missing, the request is refused.

**A body over 256 KB gets a 413**, the usual code for this case, and not a 422. Reading stops at the limit. A normal request has about 40 KB.

The service cannot check that a demand or a temperature is true, or that it was known on time.

## The bundle

`export` reads the champion from the `state` branch, changes nothing there, and writes four files, 104 KB in total:

| File | Content |
|---|---|
| `manifest.json` | Version, recipe, cutoff, last training day, data commit, code commits, package versions, sha256 of the other files |
| `model.skops` | The model, loaded with the trust list of its recipe |
| `holidays.csv` | The holiday list of elec-fr-platform |
| `check.json` | One real request and its forecast |

**The example is made again at each start.** The sha256 proves that the files are intact, but not that the result is right: another version of a package could change it. If the forecast differs by 0.000001 MW, `/ready` stays at 503. The same check runs during the build, so such a bundle never becomes an image.

The sha256 is not a signature. It finds damage, not an attacker who can also write the manifest.

## The image

| | |
|---|---|
| Name | `elec-fr-demand-api:v<model version>` |
| Size | 388 MB on disk, 128 MB compressed |
| Of which Python and Debian | about 115 MB |
| Of which packages | 271 MB, mostly SciPy, pandas, NumPy and scikit-learn |
| User | 10001, not root |

- The base image is fixed by its digest, and every package by its exact version in [requirements.txt](../../serving/requirements.txt).
- There is no pip, Git, compiler, MLflow, BigQuery client or pytest inside. The tests of the packages are removed.
- It runs with a read-only file system, without any writable folder.
- The champion is the last layer, so two champions share all the others.
- It is not published. CI builds it, checks it and drops it.

## Metrics

| Name | Labels |
|---|---|
| `elec_requests_total` | `endpoint`, `status` |
| `elec_request_duration_seconds` | `endpoint` (histogram) |
| `elec_request_errors_total` | `endpoint`, `reason` |
| `elec_model_info` | `model_version`, `recipe`, `cutoff_hour`, `last_training_day`, `data_commit` |
| `elec_ready` | none |

Unknown addresses share the label `other`. Otherwise a scanner could create thousands of series.

## Speed

Measured once on a laptop: Intel i7-10750H, 6 cores, Windows 11, Docker Desktop. The requests come from the same computer, 8 seconds for each line. **Other work was running, with the processor 30 to 45% busy**, so these are not best cases.

| Container | Clients | Median | 95% under | Requests per second |
|---|---|---|---|---|
| No limit | 1 | 94 ms | 151 ms | 9 |
| No limit | 4 | 452 ms | 601 ms | 6 |
| 1 processor, 512 MB | 1 | 75 ms | 113 ms | 12 |
| 1 processor, 512 MB | 4 | 362 ms | 484 ms | 8 |

- **One container makes one forecast at a time.** Most of the time goes to pandas, which builds the features, and Python runs it on one core. More clients only wait longer. For more traffic, add replicas, not processors.
- The gap between the first and third lines is noise, not an effect of the limit.
- This is enough for one forecast a day.

```powershell
.venv\Scripts\python serving\latency.py --url http://localhost:8000 --clients 4
```

| Container | Ready after, three starts | Memory | Stop |
|---|---|---|---|
| No limit | 5.7 to 8.7 s | 133 MB | 3.9 s, code 0 |
| 1 processor, 512 MB | 4.8 to 6.4 s | 133 MB | 1.0 s, code 0 |
| 0.5 processor, 256 MB | 9.8 to 10.6 s | 134 MB | 1.9 s, code 0 |

Memory is 138 MB after about 160 requests.

## Not proven

- **A second real champion in an image.** Version 1 is the only one so far.
- **Behaviour under long or heavy load.** The longest measurement took 8 seconds.
- **Other processors than x86-64.** The image was not built for ARM.

## Known limits

- No authentication and no request limit per caller. The service is made for a local cluster, not for the internet.
- The image is not built when the champion changes. Someone runs the two commands above.
- If a new champion is trained with other package versions, `requirements.txt` must follow. The start check notices a changed result, not the reason.
- The holiday list stops in 2031.
