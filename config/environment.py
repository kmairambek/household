"""Strict, consistent environment parsing with actionable startup failures."""

import os

from django.core.exceptions import ImproperlyConfigured


def env_bool(name, default=False):
    value = os.environ.get(name, str(default)).strip().casefold()
    if value in {"true", "1", "yes", "on"}:
        return True
    if value in {"false", "0", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be true/false, 1/0, yes/no or on/off")


def env_list(name, default=""):
    return list(
        dict.fromkeys(value.strip() for value in os.environ.get(name, default).split(",") if value.strip())
    )


def env_int(name, default, low, high):
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        raise ImproperlyConfigured(f"{name} must be a whole number from {low} to {high}")
    return value


def env_choice(name, choices, default):
    value = os.environ.get(name, default).strip().lower()
    if value not in choices:
        raise ImproperlyConfigured(f"{name} must be one of {', '.join(choices)}")
    return value
