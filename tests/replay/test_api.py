"""Phase 3: over a whole year of real data, the API gives the forecasts of the backtest."""

import pandas as pd
import pytest
from serving import client_of, make_bundle

from elec_mlops import bundle, train
from elec_mlops.backtest import backtest
from elec_mlops.recipes import DAY, RIDGE
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT
from elec_mlops.source import holidays_file

LAST_DAY = {2025: "2025-12-31", 2026: "2026-12-28"}


@pytest.mark.replay
@pytest.mark.parametrize("year", LAST_DAY)
def test_every_day_through_the_api_is_the_one_of_the_backtest(year, tmp_path):
    hours = train.load(REFERENCE_DATA_COMMIT)
    first, last = pd.Timestamp(f"{year}-01-01"), pd.Timestamp(LAST_DAY[year])
    # One model for the whole year, because a service holds only one.
    expected = backtest(RIDGE, hours, first, last, retrain="1000D")
    model = RIDGE.train(hours, first - 2 * DAY)
    holidays = holidays_file().read_text(encoding="utf-8")
    make_bundle(tmp_path / "bundle", RIDGE, model, hours, first, holidays)

    compared, refused = 0, []
    with client_of(tmp_path / "bundle") as client:
        for day, rows in expected.groupby("local_date"):
            answer = client.post("/predict", json=bundle.request_for(RIDGE, hours, day))
            if rows["forecast_mw"].isna().any():
                assert answer.status_code == 422
                refused.append(day)
                continue
            assert answer.status_code == 200, f"{day}: {answer.text}"
            forecast = [row["forecast_mw"] for row in answer.json()["forecast"]]
            assert len(forecast) == len(rows)
            assert (rows["forecast_mw"] - forecast).abs().max() < train.SAME_MW, day
            compared += len(rows)
    print(f"{year}: {compared} hours compared, {len(refused)} days refused: {refused}")
    assert compared > 8_600
