"""Phase 0 is done when the published scores come out of the public files alone."""

import pytest

from elec_mlops.reproduce import REFERENCE_DATA_COMMIT, reproduce

# From docs/reports/phase-4-forecast.md in elec-fr-platform.
PUBLISHED = {2025: (8_759, 977), 2026: (8_685, 941)}


@pytest.mark.replay
@pytest.mark.parametrize("year", PUBLISHED)
def test_the_published_error_is_reproduced(year):
    hours, mae = PUBLISHED[year]
    result = reproduce(year, REFERENCE_DATA_COMMIT)
    assert result["hours"] == hours
    assert result["mae_mw"] == pytest.approx(mae, abs=1)
