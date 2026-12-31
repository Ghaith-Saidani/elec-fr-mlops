"""Phase 2: our backtest gives the forecasts of elec_fr, and the rules work on real years."""

import elec_fr.backtest
import pandas as pd
import pytest

from elec_mlops import train
from elec_mlops.backtest import WORKERS, backtest
from elec_mlops.recipes import RIDGE, TREES
from elec_mlops.replay import compare
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT

LAST_DAY = {2025: "2025-12-31", 2026: "2026-12-28"}


@pytest.mark.replay
@pytest.mark.parametrize("retrain", ["D", "7D"])
@pytest.mark.parametrize("year", LAST_DAY)
def test_every_hour_equals_the_one_of_elec_fr(year, retrain):
    hours = train.load(REFERENCE_DATA_COMMIT)
    first, last = pd.Timestamp(f"{year}-01-01"), pd.Timestamp(LAST_DAY[year])
    ours = backtest(RIDGE, hours, first, last, retrain, WORKERS)["forecast_mw"]
    theirs = elec_fr.backtest.backtest(hours, first, last, retrain)["forecast_mw"]
    assert ours.notna().sum() > 8_600
    assert ours.index.equals(theirs.index)
    assert (ours.isna() == theirs.isna()).all()
    assert (ours - theirs).abs().max() < train.SAME_MW


@pytest.mark.replay
@pytest.mark.parametrize("year", LAST_DAY)
def test_the_rules_choose_the_ridge(year):
    hours = train.load(REFERENCE_DATA_COMMIT)
    refused = compare(RIDGE, TREES, hours, LAST_DAY[year])
    assert not refused.accepted
    assert "margin" in [reason.rule for reason in refused.reasons if not reason.passed]
