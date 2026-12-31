"""Trusted, plain-text bot messages; no HTML/Markdown interpretation."""

import json
from functools import lru_cache
from pathlib import Path

from .localization import match_locale, preference_for, resolve_locale


@lru_cache(maxsize=8)
def catalog(locale):
    root = Path(__file__).parent / "locales" / "messages"
    path = root / (locale + ".json")
    return json.loads((path if path.exists() else root / "en.json").read_text())


def message(key, *, user=None, language="", locale=None, **params):
    selected = locale or match_locale(preference_for(user)) or match_locale(language) or "en"
    return catalog(selected).get(key, catalog("en").get(key, key)).format(**params)


def bot_locale(account, actor=None):
    return (
        match_locale(preference_for(account.user))
        or match_locale(account.language_code)
        or resolve_locale(actor)
    )
