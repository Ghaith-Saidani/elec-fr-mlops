import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser

import pandas as pd
import pytest

from elec_mlops import live_score, status_page
from elec_mlops.checks import OK, PROBLEM, Check
from elec_mlops.status_page import Champion, Forecast, View, render, tag

NOW = datetime(2027, 1, 10, 14, 17, tzinfo=UTC)
EVIL = "<script>alert(1)</script>\"'&"
REASON = {"rule": "margin", "passed": False, "text": "MAE 1,386 MW against 954 MW"}


def detector(state, reason="because"):
    return {"state": state, "reason": reason, "date": "2027-01-09", "since": "2027-01-01"}


def view(scored_days=0, **changes):
    hours = pd.date_range("2027-01-01", periods=scored_days * 24, freq="h", tz="Europe/Paris")
    utc = hours.tz_convert("UTC")
    measured = pd.DataFrame({"hour_utc": utc, "demand_mw": 50_000.0, "data_status": "real_time"})
    measured["rte_forecast_mw"] = 50_700.0
    forecasts = pd.DataFrame({"hour_utc": utc, "forecast_mw": 51_234.0})
    values = {
        "made_at": NOW,
        "champion": Champion(1, "ridge-v1", pd.Timestamp("2026-12-30"), "first version", None),
        "forecast": Forecast(
            pd.Timestamp("2027-01-11"), 1, "2027-01-10T11:40:00", (4, 45_000.4), (19, 61_000.0)
        ),
        "first_day": pd.Timestamp("2027-01-01"),
        "missing": [],
        "scored": live_score.scored_hours(forecasts, measured),
        "detectors": {
            "data_drift": detector("alert"),
            "performance_drift": detector("unknown"),
            "data_status": detector("ok"),
        },
        "checks": [Check("data-drift", OK, "The input data has drifted", "fine")],
        "decisions": [
            {
                "date_utc": "2026-12-31T02:01:36Z",
                "kind": "promotion",
                "accepted": False,
                "champion_before": 1,
                "champion_after": 1,
                "candidate": {"version": 3, "recipe": "trees-v1"},
                "reasons": [REASON],
            }
        ],
    }
    return View(**values | changes)


def text_of(page):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


def section(page, name):
    return re.search(rf'<section id="{name}".*?</section>', page, re.S)[0]


@pytest.mark.parametrize("language", ["en", "fr"])
def test_every_text_from_outside_is_escaped(language):
    evil = view(
        champion=Champion(1, EVIL, pd.Timestamp("2026-12-30"), EVIL, EVIL),
        detectors={name: detector(EVIL, EVIL) for name in status_page.DETECTORS},
        checks=[Check("x", PROBLEM, EVIL, EVIL)],
        decisions=[
            {
                "date_utc": EVIL,
                "kind": EVIL,
                "accepted": False,
                "champion_before": EVIL,
                "champion_after": EVIL,
                "candidate": {"version": EVIL, "recipe": EVIL},
                "reasons": [{"rule": EVIL, "passed": True, "text": EVIL}],
            },
            {
                "date_utc": EVIL,
                "kind": "rollback",
                "accepted": True,
                "champion_before": 1,
                "champion_after": 2,
                "reason": EVIL,
            },
        ],
    )
    page = render(evil, language)
    assert "alert(1)" in page
    assert "<script>alert" not in page
    assert page.count("<script") == 1  # only ours


def test_a_tag_escapes_its_text_and_its_attributes():
    assert tag("p", "<b>", title='"x"') == '<p title="&quot;x&quot;">&lt;b&gt;</p>'
    assert tag("p", tag("b", "&")) == "<p><b>&amp;</b></p>"


def test_the_page_loads_nothing_from_elsewhere():
    page = render(view(20), "en")
    assert not re.search(r"<(img|iframe|link rel=.stylesheet|script src)", page)
    assert "default-src 'none'" in page


def test_the_page_says_when_it_was_made_and_when_it_is_out_of_date():
    page = render(view(), "en")
    assert 'data-expires="2027-01-12T02:17:00Z"' in page
    assert "10 January 2027, 15:17" in text_of(page)  # in Paris
    assert "after 12 January 2027, 03:17" in text_of(page)  # readable without JavaScript
    assert re.search(r'<p id="outdated"[^>]* hidden', page)


def test_without_a_scored_day_the_page_says_so_and_shows_no_error():
    live = section(render(view(), "en"), "live")
    assert "Not enough days yet" in live
    assert "<table" not in live


def test_a_few_scored_days_are_shown_with_a_warning():
    live = section(render(view(3), "en"), "live")
    assert "3 scored days" in live and "14" in live
    assert "1,234" in live and "real time" in live
    assert "too few" not in section(render(view(14), "en"), "live")


def test_the_live_error_is_unknown_when_the_data_could_not_be_read():
    live = section(render(view(scored=None, detectors=None), "en"), "live")
    assert "could not be read" in live
    assert "Not enough days yet" not in live


def test_live_results_and_replays_never_share_a_section():
    page = render(view(20), "en")
    for name in ("live", "forecast"):
        assert "LIVE" in section(page, name) and "REPLAY" not in section(page, name)
    decisions = section(page, "decisions")
    assert "REPLAY" in decisions and "LIVE" not in decisions
    assert "MAE 1,386 MW" not in section(page, "live")


def test_a_state_is_written_and_not_only_coloured():
    drift = text_of(section(render(view(), "en"), "drift"))
    for word in ("Alert", "Unknown", "OK"):
        assert word in drift


def test_current_problems_missing_days_and_a_hold_are_shown():
    champion = Champion(1, "ridge-v1", pd.Timestamp("2026-12-30"), "x", "too low")
    page = render(
        view(
            checks=[Check("stale-data", PROBLEM, "The public data is not updated", "old")],
            missing=[pd.Timestamp("2027-01-05")],
            champion=champion,
        ),
        "en",
    )
    assert "The public data is not updated" in section(page, "problems")
    assert "5 January 2027" in section(page, "forecast")
    assert "too low" in section(page, "champion")
    assert "No problem" in section(render(view(), "en"), "problems")


def test_the_age_of_the_champion_is_counted_from_its_last_training_day():
    assert "11 days" in text_of(section(render(view(), "en"), "champion"))
    assert "11 jours" in text_of(section(render(view(), "fr"), "champion"))
    young = view(champion=Champion(1, "ridge-v1", pd.Timestamp("2027-01-09"), "x", None))
    assert "1 day " in text_of(section(render(young, "en"), "champion"))


def test_french_page_in_french():
    page = render(view(3), "fr")
    assert '<html lang="fr"' in page
    assert "1er janvier 2027" in text_of(render(view(), "fr"))
    assert "1 234" in page.replace("\u202f", " ")
    assert "Not enough" not in page and "Unknown" not in page


def test_both_languages_have_the_same_texts():
    assert status_page.TEXT["en"].keys() == status_page.TEXT["fr"].keys()


@pytest.mark.parametrize("language", ["en", "fr"])
def test_every_tag_is_closed(language):
    class Stack(HTMLParser):
        void, open = {"meta", "link", "br"}, []

        def handle_starttag(self, name, attributes):
            if name not in self.void:
                self.open.append(name)

        def handle_endtag(self, name):
            assert self.open.pop() == name

    parser = Stack()
    parser.feed(render(view(20), language))
    assert parser.open == []


def test_a_page_for_an_empty_history(tmp_path):
    page = render(view(forecast=None, first_day=None, decisions=[], detectors=None), "en")
    assert "No live forecast" in section(page, "forecast")


def test_forecast_summary_reads_the_newest_day():
    local = pd.date_range("2027-01-01", periods=48, freq="h")
    stored = pd.DataFrame(
        {
            "local_time": local,
            "forecast_mw": [float(50_000 + n) for n in range(48)],
            "model_version": 1,
            "made_at_utc": "2026-12-31T11:40:00",
        }
    )
    summary = status_page.last_forecast(stored)
    assert summary.day == pd.Timestamp("2027-01-02")
    assert (summary.lowest, summary.highest) == ((0, 50_024.0), (23, 50_047.0))
    assert status_page.last_forecast(stored.iloc[:0]) is None
    assert json.dumps(summary.version) == "1"
