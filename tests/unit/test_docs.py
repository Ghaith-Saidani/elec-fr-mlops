"""The documents must stay true: links, commands, and the same facts in both languages."""

import argparse
import re

import pytest

from elec_mlops import __main__ as cli
from elec_mlops.source import ROOT

DOCS = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md")]
DOCS = [file for file in DOCS if not file.name.endswith(".local.md")]
ENGLISH, FRENCH = (
    (ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "README.fr.md")
)


def numbers(text: str) -> list[str]:
    """Every number in the text, without its separators: 1,386 and 1 386 are the same."""
    text = re.sub(r"```.*?```|\]\([^)]*\)", " ", text, flags=re.S)
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)|(?<=\d),(?=\d{3}\b)", "", text)
    text = text.replace("1er", "1")
    return sorted(re.findall(r"\d+(?:[.,]\d+)?", text.replace(",", ".")))


@pytest.mark.parametrize("file", DOCS, ids=lambda file: file.name)
def test_links_inside_the_repository_exist(file):
    links = re.findall(r"\]\((?!https?:|#)([^)#\s]+)", file.read_text(encoding="utf-8"))
    missing = [link for link in links if not (file.parent / link).exists()]
    assert missing == []


def test_both_languages_give_the_same_numbers():
    assert numbers(ENGLISH) == numbers(FRENCH)


def test_both_languages_have_the_same_structure():
    def shape(text):
        return re.findall(r"^(#+|\||- |```)", text, flags=re.M)

    assert shape(ENGLISH) == shape(FRENCH)


def test_both_languages_give_the_same_commands():
    def commands(text):
        return re.findall(r"```powershell\n(.*?)```", text, flags=re.S)

    assert commands(ENGLISH) == commands(FRENCH) != []


def test_every_command_in_the_docs_exists(monkeypatch):
    parsers = []
    original = argparse._SubParsersAction.add_parser

    def remember(self, name, **options):
        parsers.append(name)
        return original(self, name, **options)

    monkeypatch.setattr(argparse._SubParsersAction, "add_parser", remember)
    cli.parse(["latest"])
    text = "\n".join(file.read_text(encoding="utf-8") for file in DOCS)
    used = set(re.findall(r"python -m elec_mlops ([a-z][a-z-]*)", text))
    assert used
    assert used <= set(parsers)
