"""A language is only files. Adding one must not need a line of Python."""

import json
import shutil
from pathlib import Path

import pytest

import household.planning as planning
import household.telegram_messages as messages
from household.planning import intent_for, names_nothing
from household.telegram_messages import message

LOCALES = Path(planning.__file__).with_name("locales")


def clear():
    planning.intent_tables.cache_clear()
    planning.bundled_tables.cache_clear()
    messages.catalog.cache_clear()


@pytest.fixture
def invented(tmp_path, monkeypatch):
    """A language nobody ships: its words are given only in new files."""
    shutil.copytree(LOCALES, tmp_path / "locales")
    words = json.loads((LOCALES / "en.json").read_text())
    replaced = {"build": ["faru"], "space_nouns": ["liston"], "small_words": ["novan"], "read": ["montru"]}
    (tmp_path / "locales" / "eo.json").write_text(
        json.dumps({**{k: [] for k in words}, "language_name": words["language_name"], **replaced})
    )
    (tmp_path / "locales" / "messages" / "eo.json").write_text(json.dumps({"ask_what_to_keep": "Kion?"}))
    for module in (planning, messages):
        monkeypatch.setattr(module, "__file__", str(tmp_path / "module.py"))
    clear()
    yield
    clear()


def test_a_new_language_needs_only_files(invented):
    context = {"resources": [{"kind": "type"}]}
    assert intent_for("Faru liston de libroj", context, "eo") == "create_space"
    assert intent_for("Montru librojn", context, "eo") == "read"
    assert names_nothing("Faru novan liston", "eo") and not names_nothing("Faru liston de libroj", "eo")
    assert message("ask_what_to_keep", locale="eo") == "Kion?"
    # What a translation leaves out is said in English instead of failing.
    assert message("ask_what_to_remind", locale="eo") == message("ask_what_to_remind", locale="en")


def test_the_words_of_every_language_work_whatever_the_interface_speaks(invented):
    assert names_nothing("Faru novan liston", "en")
