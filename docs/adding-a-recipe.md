# Adding a recipe

A recipe says how to make a model. Once it is in the list of [recipes.py](../src/elec_mlops/recipes.py), the weekly job trains it, compares it with the champion over a year, and promotes it if it passes the [rules](../src/elec_mlops/promotion.py). Nothing else has to change.

## What to write

```python
NOON = Recipe(
    name="noon-v1",
    cutoff_hour=12,
    history_days=15,
    build_features=noon_features,
    make_model=NoonModel,
    trusted=("elec_mlops.noon.NoonModel",),
)
```

| Field | Meaning |
|---|---|
| `name` | Identifies the recipe. **Change it when the features or the model change**, or the rules will take the new model for a refresh of the old one |
| `cutoff_hour` | Hour in Paris on day D, for a forecast of day D+1. 0 is midnight, 12 is noon |
| `history_days` | How many days before the target day the features need. The backtest and the live job give no more |
| `build_features` | A function: one row per hour in, one row of features per hour out, with the same index |
| `make_model` | Makes an empty model, with `fit(features, local_hour, demand)` and `predict(features, local_hour)` |
| `trusted` | Classes of your own that the stored model contains. Any other class is refused when it is loaded |

Then add it to `RECIPES`.

## What a recipe receives

Only the columns of `INPUTS`. RTE's forecast is not one of them, because nobody knows when it is published.

For the day being forecast, demand after the cutoff is already removed. With a noon cutoff, the last known hour is 11:00, which covers 11:00 to 12:00.

**Two traps with noon:**

- The hours of day D are known up to 11:00, and unknown after. A feature such as "same hour the day before" is therefore missing for the afternoon. An hour with a missing feature gets no forecast, so afternoon hours need another feature.
- **The past does not look like that.** In the older rows used for training, the whole day is there. If a feature uses the afternoon of day D, training sees it but the forecast does not. Build every feature from hours before 12:00 only.

The second trap is what the leakage test looks for.

## Tests

```powershell
.venv\Scripts\python -m pytest tests/contract
```

A recipe in the list is tested without writing a line:

- changing every demand value after the cutoff changes neither features nor forecast, clock changes included;
- the last hour before the cutoff is really used;
- `history_days` is enough;
- each day gets one number per hour, with 23 hours in spring;
- training twice gives the same forecast, and so does the stored model.

[toys.py](../tests/toys.py) has a very small noon recipe, which forecasts the average of the morning. It only proves that the interface works. A second one cheats by one hour, and the leakage test catches it.

Then compare it with the champion on 2025:

```powershell
.venv\Scripts\python -m elec_mlops compare --challenger noon-v1 --last-day 2025-12-31
```

Make your choices on 2025. Look at 2026 once, at the end.

## Live

The daily job runs at 12:37 in Paris. It reads the hours of the morning from éco2mix, because the files of elec-fr-platform do not have them yet. It refuses to run before the cutoff, or if the last hour before it has no demand yet. In that case the day stays missing.
