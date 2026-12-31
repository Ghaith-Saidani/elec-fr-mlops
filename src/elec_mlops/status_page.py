"""The public status page: one HTML file per language, with no framework and nothing to download.

`collect` reads the files, `render` only turns a `View` into text. Every text goes through `tag`,
which escapes it, so a reason from the log can never become HTML.
"""

import base64
import hashlib
import html
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from elec_mlops import champion, checks, decisions, live, live_score, state, train
from elec_mlops.drift import MIN_ERROR_DAYS
from elec_mlops.recipes import PARIS

REPOSITORY = "https://github.com/Ghaith-Saidani/elec-fr-mlops"
EXPIRES = timedelta(hours=36)  # made once a day, and GitHub can start hours late
WINDOWS = (1, 7, 28)  # days
DETECTORS = ("data_drift", "performance_drift", "data_status")
LAST_DECISIONS = 6
FILES = {"en": "index.html", "fr": "fr/index.html"}


@dataclass(frozen=True)
class Champion:
    version: int
    recipe: str
    last_training_day: pd.Timestamp
    reason: str
    hold: str | None  # reason of the rollback that stops automatic changes


@dataclass(frozen=True)
class Forecast:
    day: pd.Timestamp
    version: int
    made_at_utc: str
    lowest: tuple[int, float]  # hour in Paris, MW
    highest: tuple[int, float]


@dataclass(frozen=True)
class View:
    """All that the page shows. `scored` and `detectors` are None if the data was unreadable."""

    made_at: datetime
    champion: Champion
    forecast: Forecast | None
    first_day: pd.Timestamp | None
    missing: list[pd.Timestamp]
    scored: pd.DataFrame | None
    detectors: dict | None
    checks: list[checks.Check]
    decisions: list[dict]


def collect(
    folder: Path,
    report: dict | None,
    measured: pd.DataFrame | None,
    found: list[checks.Check],
    now: datetime,
) -> View:
    client = state.client(folder)
    version = champion.checked_champion(client, folder)
    run = client.get_run(version.run_id)
    log = decisions.read(folder)
    hold = decisions.hold(log)
    stored = live.read(folder)
    days = live_days(stored)
    return View(
        made_at=now,
        champion=Champion(
            int(version.version),
            train.recipe_of(run).name,
            pd.Timestamp(run.data.params["last_training_day"]),
            version.tags.get("champion_reason", ""),
            hold["reason"] if hold else None,
        ),
        forecast=last_forecast(stored),
        first_day=min(days, default=None),
        missing=checks.missing_days(days, now),
        scored=None if measured is None else live_score.scored_hours(stored, measured),
        detectors=report and report["detectors"],
        checks=found,
        decisions=log[: -LAST_DECISIONS - 1 : -1],
    )


def live_days(stored: pd.DataFrame) -> list[pd.Timestamp]:
    return sorted(stored["local_time"].dt.normalize().unique())


def last_forecast(stored: pd.DataFrame) -> Forecast | None:
    if stored.empty:
        return None
    day = stored["local_time"].max().normalize()
    rows = stored[stored["local_time"] >= day]
    low, high = (
        (rows.at[row, "local_time"].hour, float(rows.at[row, "forecast_mw"]))
        for row in (rows["forecast_mw"].idxmin(), rows["forecast_mw"].idxmax())
    )
    first = rows.iloc[0]
    return Forecast(day, int(first["model_version"]), str(first["made_at_utc"]), low, high)


def write(view: View, folder: Path) -> None:
    for language, name in FILES.items():
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(render(view, language), encoding="utf-8", newline="\n")


# HTML


class Html(str):
    """Text that `tag` has already escaped."""


def tag(name: str, *children, **attributes) -> Html:
    """One element. Everything inside is escaped, unless it is already an element."""
    inside = "".join(
        child if isinstance(child, Html) else html.escape(str(child)) for child in children
    )
    written = "".join(
        f" {key.rstrip('_').replace('_', '-')}"
        + ("" if value is True else f'="{html.escape(str(value))}"')
        for key, value in attributes.items()
        if value not in (None, False)
    )
    return Html(f"<{name}{written}>{inside}</{name}>")


def join(parts) -> Html:
    return Html("".join(part if isinstance(part, Html) else html.escape(part) for part in parts))


MONTHS = {
    "en": "January February March April May June July August September October November December",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
}


def show_day(day: pd.Timestamp, language: str) -> str:
    number = "1er" if language == "fr" and day.day == 1 else day.day
    return f"{number} {MONTHS[language].split()[day.month - 1]} {day.year}"


def show_time(moment, language: str) -> str:
    """A moment in UTC, shown in Paris."""
    local = pd.Timestamp(moment).tz_convert(PARIS)
    return f"{show_day(local, language)}, {local:%H:%M}"


def show_mw(value: float, language: str, sign: bool = False) -> str:
    if pd.isna(value):
        return "–"
    text = f"{round(value):{'+' if sign else ''},}"
    return (text.replace(",", "\u202f") if language == "fr" else text) + "\u00a0MW"


SYMBOLS = {"ok": "✓", "warning": "!", "alert": "✕", "unknown": "?"}


def show_state(name: str, words: dict) -> Html:
    """A symbol and a word: the colour only repeats them."""
    known = name if name in SYMBOLS else "unknown"
    return tag("strong", f"{SYMBOLS[known]} {words[known]}", class_=f"state {known}")


def english(text: str, language: str) -> Html:
    """Text of the log, which is only written in English."""
    return tag("span", text, lang=None if language == "en" else "en")


def render(view: View, language: str) -> str:
    text = TEXT[language]
    expires = view.made_at + EXPIRES
    other = "fr" if language == "en" else "en"
    link = {"en": "fr/", "fr": "../"}[language]
    main = tag(
        "main",
        tag("p", text["outdated"], id="outdated", role="alert", hidden=True),
        tag("p", tag("a", text["other"], href=link, lang=other, hreflang=other), class_="language"),
        tag("h1", text["title"]),
        tag("p", text["intro"]),
        tag(
            "p",
            text["made"].format(
                made=show_time(view.made_at, language), expires=show_time(expires, language)
            ),
            class_="made",
        ),
        problems(view, language),
        live_error(view, language),
        forecast(view, language),
        champion_now(view, language),
        drift(view, language),
        last_decisions(view, language),
        tag("footer", join(footer(language))),
    )
    policy = (
        f"default-src 'none'; style-src '{digest(STYLE)}'; script-src '{digest(SCRIPT)}'; "
        "img-src data:; base-uri 'none'; form-action 'none'"
    )
    return (
        "<!doctype html>\n"
        f'<html lang="{language}" data-expires="{expires:%Y-%m-%dT%H:%M:%SZ}">\n<head>\n'
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        f'<meta name="description" content="{html.escape(text["intro"])}">\n'
        '<link rel="icon" href="data:,">\n'
        f"{tag('title', text['title'])}\n<style>{STYLE}</style>\n</head>\n<body>\n"
        f"{main}\n<script>{SCRIPT}</script>\n</body>\n</html>\n"
    )


def digest(content: str) -> str:
    """Lets the browser run this exact text and nothing else."""
    return "sha256-" + base64.b64encode(hashlib.sha256(content.encode()).digest()).decode()


def section(name: str, title: str, *children, kind: str | None = None) -> Html:
    label = [" ", tag("span", kind, class_=f"kind {name}")] if kind else []
    return tag("section", tag("h2", title, *label), *children, id=name)


def problems(view: View, language: str) -> Html:
    text = TEXT[language]
    found = [check for check in view.checks if check.state == checks.PROBLEM]
    if found:
        body = tag(
            "ul",
            *(
                tag(
                    "li",
                    show_state("alert", text["states"]),
                    " ",
                    english(f"{check.title}: {check.reason}", language),
                )
                for check in found
            ),
        )
    else:
        body = tag("p", show_state("ok", text["states"]), " ", text["no_problem"])
    unknown = sum(check.state == checks.UNKNOWN for check in view.checks)
    note = [tag("p", text["unknown_checks"].format(unknown))] if unknown else []
    issues = tag("a", text["issues"], href=f"{REPOSITORY}/issues?q=author%3Aapp%2Fgithub-actions")
    return section("problems", text["problems"], body, *note, tag("p", issues))


def live_error(view: View, language: str) -> Html:
    text = TEXT[language]
    kind, title = text["live"], text["live_error"]
    if view.scored is None:
        return section("live", title, tag("p", text["unreadable"]), kind=kind)
    if view.scored.empty:
        first = show_day(view.first_day, language) if view.first_day else "–"
        return section("live", title, tag("p", text["no_score"].format(first)), kind=kind)

    days = view.scored["day"].nunique()
    last = view.scored["day"].max()
    notes = [tag("p", text["until"].format(day=show_day(last, language), days=days))]
    if days < MIN_ERROR_DAYS:
        notes.append(tag("p", tag("strong", text["too_few"].format(MIN_ERROR_DAYS))))
    rows = []
    for length in WINDOWS:
        row = live_score.rolling(view.scored, length).iloc[-1]
        values = [
            show_mw(row["mae"], language),
            show_mw(row["bias"], language, sign=True),
            show_mw(row["mae_same_hours"], language),
            show_mw(row["rte_mae"], language),
            show_mw(row["rte_bias"], language, sign=True),
            f"{row['hours']} / {row['rte_hours']}",
            text["statuses"].get(row["data_status"], row["data_status"]),
        ]
        head = tag("th", text["window"][length], scope="row")
        rows.append(tag("tr", head, *(tag("td", value) for value in values)))
    table = tag(
        "table",
        tag("thead", tag("tr", *(tag("th", name, scope="col") for name in text["columns"]))),
        tag("tbody", *rows),
    )
    # A wide table scrolls alone on a phone, also with the keyboard.
    scroll = tag("div", table, class_="scroll", tabindex=0, role="region", aria_label=title)
    return section("live", title, *notes, scroll, tag("p", text["explain"]), kind=kind)


def forecast(view: View, language: str) -> Html:
    text = TEXT[language]
    title, last = text["forecast"], view.forecast
    if last is None:
        return section("forecast", title, tag("p", text["no_forecast"]), kind=text["live"])
    made = show_time(pd.Timestamp(last.made_at_utc, tz="UTC"), language)
    items = [
        (text["day"], show_day(last.day, language)),
        (text["lowest"], f"{show_mw(last.lowest[1], language)}, {last.lowest[0]:02}:00"),
        (text["highest"], f"{show_mw(last.highest[1], language)}, {last.highest[0]:02}:00"),
        (text["made_by"], text["made_by_version"].format(last.version, made)),
        (text["missing"], ", ".join(show_day(d, language) for d in view.missing) or text["none"]),
    ]
    return section("forecast", title, facts(items), kind=text["live"])


def champion_now(view: View, language: str) -> Html:
    text, now = TEXT[language], view.champion
    today = pd.Timestamp(view.made_at).tz_convert(PARIS).tz_localize(None).normalize()
    age = (today - now.last_training_day).days
    items = [
        (text["version"], f"{now.version} ({now.recipe})"),
        (text["trained"], show_day(now.last_training_day, language)),
        (text["age"], text["day_unit" if age == 1 else "days"].format(age)),
        (text["why"], english(now.reason, language)),
    ]
    if now.hold is not None:
        items.append((text["hold"], english(now.hold, language)))
    return section("champion", text["champion"], facts(items))


def facts(items: list) -> Html:
    return tag("dl", *(tag("div", tag("dt", name), tag("dd", value)) for name, value in items))


def drift(view: View, language: str) -> Html:
    text = TEXT[language]
    if view.detectors is None:
        return section("drift", text["drift"], tag("p", text["unreadable"]))
    items = []
    for name in DETECTORS:
        detector = view.detectors[name]
        reason = english(f" {detector['reason']}", language)
        items.append(
            (text["detectors"][name], join([show_state(detector["state"], text["states"]), reason]))
        )
    return section("drift", text["drift"], facts(items))


def last_decisions(view: View, language: str) -> Html:
    text = TEXT[language]
    title, kind = text["decisions"], text["replay"]
    if not view.decisions:
        return section("decisions", title, tag("p", text["none"]), kind=kind)
    entries = [decision_entry(decision, language) for decision in view.decisions]
    note = tag("p", text["replay_note"])
    log = tag("a", text["log"], href=f"{REPOSITORY}/blob/state/decisions.jsonl")
    return section(
        "decisions", title, note, tag("ol", *entries, reversed=True), tag("p", log), kind=kind
    )


def decision_entry(decision: dict, language: str) -> Html:
    text = TEXT[language]
    kind = text["kinds"].get(decision["kind"], decision["kind"])
    accepted = text["accepted" if decision["accepted"] else "refused"]
    candidate = decision.get("candidate")
    who = f", version {candidate['version']} ({candidate['recipe']})" if candidate else ""
    change = f"{decision['champion_before']} → {decision['champion_after']}"
    if "reasons" in decision:
        reasons = [
            tag(
                "li",
                text["passed" if reason["passed"] else "failed"],
                " ",
                english(f"{reason['rule']}: {reason['text']}", language),
            )
            for reason in decision["reasons"]
        ]
    else:
        reasons = [tag("li", english(decision["reason"], language))]
    return tag(
        "li",
        tag("strong", f"{kind}{who}: {accepted}"),
        Html("<br>"),
        tag("small", f"{decision['date_utc']} · {text['champion_change']} {change}"),
        tag("ul", *reasons),
    )


def footer(language: str) -> list:
    text = TEXT[language]
    return [
        tag("p", tag("a", text["code"], href=REPOSITORY)),
        tag(
            "p",
            text["sources"],
            tag("a", "RTE / ODRÉ", href="https://odre.opendatasoft.com/"),
            " (Licence Ouverte 2.0), ",
            tag("a", "Open-Meteo.com", href="https://open-meteo.com/"),
            " (CC BY 4.0).",
        ),
    ]


SCRIPT = (
    "if(Date.now()>Date.parse(document.documentElement.dataset.expires))"
    'document.getElementById("outdated").hidden=false;'
)

STYLE = """
:root{--back:#fff;--text:#1b1f24;--soft:#57606a;--line:#d0d7de;--link:#0550ae;
--good:#116329;--bad:#a40e26;--care:#7d4e00}
@media(prefers-color-scheme:dark){:root{--back:#12161b;--text:#e8ebee;--soft:#a5afb9;
--line:#3a434d;--link:#8cc2ff;--good:#6fdd8b;--bad:#ff9d97;--care:#f0c15a}}
*{box-sizing:border-box}
body{margin:0;background:var(--back);color:var(--text);font:1rem/1.55 system-ui,sans-serif}
main{max-width:46rem;margin:auto;padding:1rem;overflow-wrap:anywhere}
h1{font-size:1.6rem;line-height:1.25;margin:.5rem 0}
h2{font-size:1.15rem;margin:0 0 .5rem}
section{border-top:1px solid var(--line);padding:1.1rem 0}
section p{margin:.5rem 0}
a{color:var(--link)}
.language{text-align:right;margin:0}
.made,small,footer{color:var(--soft)}
#outdated{border:3px solid var(--bad);padding:.75rem;font-weight:700}
.kind{font-size:.7rem;letter-spacing:.05em;border:1px solid;padding:.1rem .4rem;
border-radius:.25rem;vertical-align:middle;white-space:nowrap}
.kind.decisions{border-style:dashed}
.ok{color:var(--good)}.alert{color:var(--bad)}.warning,.unknown{color:var(--care)}
dl{margin:0}
dl div{display:flex;flex-wrap:wrap;gap:0 1rem;padding:.3rem 0}
dt{flex:0 0 11rem;color:var(--soft)}
dd{flex:1 1 15rem;margin:0}
.scroll{overflow-x:auto}
table{border-collapse:collapse;font-variant-numeric:tabular-nums;overflow-wrap:normal}
th,td{text-align:right;padding:.35rem .6rem;border-bottom:1px solid var(--line);vertical-align:top}
th:first-child{text-align:left;white-space:nowrap}
td{white-space:nowrap}
ol,ul{padding-left:1.4rem}
ol>li{margin-bottom:1rem}
"""

TEXT = {
    "en": {
        "title": "French electricity demand: status of the forecast",
        "intro": "Every day, a model forecasts the French electricity demand of tomorrow. This "
        "page shows which model does it, how well, and what is wrong.",
        "other": "Français",
        "made": "Made on {made}, Paris time, once a day. If you read this after {expires}, the "
        "page is out of date.",
        "outdated": "✕ This page is out of date: it was not made again when it should have been. "
        "Do not trust what it says about today.",
        "live": "LIVE",
        "replay": "REPLAY",
        "problems": "Problems now",
        "no_problem": "No problem found.",
        "unknown_checks": "Checks that could not give an answer: {}.",
        "issues": "All alerts on GitHub",
        "states": {"ok": "OK", "warning": "Warning", "alert": "Alert", "unknown": "Unknown"},
        "live_error": "Error of the live forecasts",
        "unreadable": "Unknown: the public data could not be read today.",
        "no_score": "Not enough days yet: no live forecast can be compared with the measured "
        "demand so far. First live day: {}.",
        "until": "Up to {day}. {days} scored days in total.",
        "too_few": "This is too few to judge the model: at least {} days are needed.",
        "window": {1: "Last scored day", 7: "Last 7 days", 28: "Last 28 days"},
        "columns": [
            "Period",
            "Our average error",
            "Our bias",
            "Ours, same hours as RTE",
            "RTE's average error",
            "RTE's bias",
            "Hours, ours / RTE",
            "Demand data",
        ],
        "statuses": {
            "real_time": "real time",
            "consolidated": "consolidated",
            "final": "final",
            "mixed": "mixed",
        },
        "explain": "A positive bias means that the forecast is too high. RTE later replaces "
        "real-time data by consolidated data, about 1 GW higher, so these numbers can change.",
        "forecast": "Last live forecast",
        "no_forecast": "No live forecast yet.",
        "day": "Day",
        "lowest": "Lowest hour",
        "highest": "Highest hour",
        "made_by": "Made by",
        "made_by_version": "version {}, on {}",
        "missing": "Missed days, for good",
        "none": "none",
        "champion": "Current model (champion)",
        "version": "Version",
        "trained": "Trained up to",
        "age": "Age",
        "day_unit": "{} day",
        "days": "{} days",
        "why": "Chosen because",
        "hold": "Automatic changes stopped",
        "drift": "Drift",
        "detectors": {
            "data_drift": "Input data",
            "performance_drift": "Live errors",
            "data_status": "Status of the data",
        },
        "decisions": "Last decisions about the model",
        "replay_note": "The errors below come from replays: past days forecast again as if they "
        "were not known. They are not live results.",
        "kinds": {
            "promotion": "Promotion",
            "refresh": "Refresh",
            "rollback": "Rollback",
            "release": "Release",
        },
        "accepted": "accepted",
        "refused": "refused",
        "passed": "✓ passed:",
        "failed": "✕ failed:",
        "champion_change": "champion",
        "log": "Full decision log",
        "code": "Code and explanations on GitHub",
        "sources": "Data: ",
    },
    "fr": {
        "title": "Consommation électrique française : état de la prévision",
        "intro": "Chaque jour, un modèle prévoit la consommation électrique française du "
        "lendemain. Cette page montre quel modèle le fait, avec quelle erreur, et ce qui ne va "
        "pas.",
        "other": "English",
        "made": "Page créée le {made}, heure de Paris, une fois par jour. Si vous la lisez après "
        "le {expires}, elle est périmée.",
        "outdated": "✕ Cette page est périmée : elle n'a pas été refaite à temps. Ne vous fiez "
        "pas à ce qu'elle dit d'aujourd'hui.",
        "live": "EN DIRECT",
        "replay": "REJEU",
        "problems": "Problèmes en cours",
        "no_problem": "Aucun problème détecté.",
        "unknown_checks": "Contrôles sans réponse : {}.",
        "issues": "Toutes les alertes sur GitHub",
        "states": {"ok": "OK", "warning": "Attention", "alert": "Alerte", "unknown": "Inconnu"},
        "live_error": "Erreur des prévisions en direct",
        "unreadable": "Inconnu : les données publiques n'ont pas pu être lues aujourd'hui.",
        "no_score": "Pas encore assez de jours : aucune prévision en direct ne peut être comparée "
        "à la consommation mesurée pour l'instant. Premier jour en direct : {}.",
        "until": "Jusqu'au {day}. Jours évalués au total : {days}.",
        "too_few": "C'est trop peu pour juger le modèle : il faut au moins {} jours.",
        "window": {1: "Dernier jour évalué", 7: "7 derniers jours", 28: "28 derniers jours"},
        "columns": [
            "Période",
            "Notre erreur moyenne",
            "Notre biais",
            "La nôtre, mêmes heures que RTE",
            "Erreur moyenne de RTE",
            "Biais de RTE",
            "Heures, nous / RTE",
            "Données de consommation",
        ],
        "statuses": {
            "real_time": "temps réel",
            "consolidated": "consolidées",
            "final": "définitives",
            "mixed": "mélangées",
        },
        "explain": "Un biais positif veut dire que la prévision est trop haute. RTE remplace "
        "ensuite les données temps réel par des données consolidées, environ 1 GW plus hautes : "
        "ces chiffres peuvent donc changer.",
        "forecast": "Dernière prévision en direct",
        "no_forecast": "Pas encore de prévision en direct.",
        "day": "Jour",
        "lowest": "Heure la plus basse",
        "highest": "Heure la plus haute",
        "made_by": "Faite par",
        "made_by_version": "la version {}, le {}",
        "missing": "Jours manqués, définitivement",
        "none": "aucun",
        "champion": "Modèle actuel (champion)",
        "version": "Version",
        "trained": "Entraîné jusqu'au",
        "age": "Âge",
        "day_unit": "{} jour",
        "days": "{} jours",
        "why": "Raison du choix",
        "hold": "Changements automatiques arrêtés",
        "drift": "Dérive",
        "detectors": {
            "data_drift": "Données d'entrée",
            "performance_drift": "Erreurs en direct",
            "data_status": "Statut des données",
        },
        "decisions": "Dernières décisions sur le modèle",
        "replay_note": "Les erreurs ci-dessous viennent de rejeux : des jours passés, prévus de "
        "nouveau comme s'ils n'étaient pas connus. Ce ne sont pas des résultats en direct. Le "
        "journal est écrit en anglais.",
        "kinds": {
            "promotion": "Promotion",
            "refresh": "Réentraînement",
            "rollback": "Retour en arrière",
            "release": "Reprise",
        },
        "accepted": "accepté",
        "refused": "refusé",
        "passed": "✓ réussi :",
        "failed": "✕ échoué :",
        "champion_change": "champion",
        "log": "Journal complet des décisions",
        "code": "Code et explications sur GitHub",
        "sources": "Données : ",
    },
}
