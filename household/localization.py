"""Validated household display metadata and account-wide language preference."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pycountry
from django.conf import settings
from pydantic import Field

from household_sdk.contracts import Contract

from .kernel import fail
from .models import UserPreference


def match_locale(value):
    value = (value or "").strip().replace("_", "-").casefold()
    enabled = {locale.casefold(): locale for locale in settings.HOUSEHOLD_LOCALES}
    return enabled.get(value) or enabled.get(value.split("-", 1)[0])


def validate_locale(value, inherit=False):
    if value == "" and inherit:
        return ""
    if value not in settings.HOUSEHOLD_LOCALES:
        fail(
            "invalid_locale",
            "Choose an enabled language",
            422,
            params={"locales": settings.HOUSEHOLD_LOCALES},
        )
    return value


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError, TypeError):
        fail("invalid_timezone", "Choose a valid IANA timezone", 422)
    return value


def validate_currency(value):
    if len(value) != 3 or pycountry.currencies.get(alpha_3=value) is None:
        fail("invalid_currency", "Choose an ISO 4217 currency code", 422)
    return value


def preference_for(user):
    if user is None or not user.is_authenticated:
        return ""
    return UserPreference.objects.filter(user=user).values_list("locale", flat=True).first() or ""


def preferences_for(user):
    if user is not None and user.is_authenticated:
        preference = UserPreference.objects.filter(user=user).values("locale", "theme_scheme").first()
        if preference:
            return preference
    return {"locale": "", "theme_scheme": "inherit"}


def resolve_locale(actor=None, requested="", request=None):
    user = actor.user if actor is not None else getattr(request, "user", None)
    if preferred := match_locale(preference_for(user)):
        return preferred
    if actor is not None and (household_locale := match_locale(actor.household.locale)):
        return household_locale
    if request is not None:
        requested = requested or request.META.get("HTTP_X_HOUSEHOLD_LOCALE", "")
        requested = (
            requested or request.META.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        )
    return match_locale(requested) or settings.HOUSEHOLD_DEFAULT_LOCALE


def client_config(request=None, actor=None):
    return {
        "locales": settings.HOUSEHOLD_LOCALES,
        "default_locale": settings.HOUSEHOLD_DEFAULT_LOCALE,
        "default_timezone": settings.HOUSEHOLD_DEFAULT_TIMEZONE,
        "default_currency": settings.HOUSEHOLD_DEFAULT_CURRENCY,
        "passkeys_enabled": settings.WEBAUTHN_ENABLED,
        "passkey_origins": settings.WEBAUTHN_ORIGINS if settings.WEBAUTHN_ENABLED else [],
        "telegram": {
            "enabled": settings.TELEGRAM_MODE != "off",
            "bot_username": settings.TELEGRAM_BOT_USERNAME,
            "app_name": settings.TELEGRAM_APP_NAME,
        },
    }


def household_defaults():
    return {
        "locale": settings.HOUSEHOLD_DEFAULT_LOCALE,
        "timezone": settings.HOUSEHOLD_DEFAULT_TIMEZONE,
        "currency": settings.HOUSEHOLD_DEFAULT_CURRENCY,
    }


class HomeChoices(Contract):
    """What somebody may choose while creating a household. Anything left out is the installation's default."""

    locale: str | None = Field(default=None, max_length=20)
    timezone: str | None = Field(default=None, max_length=64)
    currency: str | None = Field(default=None, max_length=3)

    def basics(self):
        checks = {"locale": validate_locale, "timezone": validate_timezone, "currency": validate_currency}
        chosen = {name: check(value) for name, check in checks.items() if (value := getattr(self, name))}
        return {**household_defaults(), **chosen}
