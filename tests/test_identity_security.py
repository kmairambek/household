import asyncio
from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory
from django.utils import timezone
from test_accounts import request_for

from config.environment import env_bool, env_list
from household import auth_security, db
from household.accounts import create_household
from household.api import session
from household.auth_security import client_ip, login_budget, password_budget, registration_budget
from household.kernel import KernelError
from household.localization import resolve_locale, validate_currency, validate_locale, validate_timezone
from household.models import LoginThrottle, UserPreference


@pytest.mark.parametrize(
    "value,expected",
    [
        (" TRUE ", True),
        ("Yes", True),
        ("ON", True),
        ("1", True),
        (" false ", False),
        ("No", False),
        ("OFF", False),
        ("0", False),
    ],
)
def test_boolean_environment_parsing_is_consistent(monkeypatch, value, expected):
    monkeypatch.setenv("IDENTITY_BOOL_TEST", value)
    assert env_bool("IDENTITY_BOOL_TEST") is expected


def test_environment_rejects_invalid_boolean_and_trims_host_list(monkeypatch):
    monkeypatch.setenv("IDENTITY_BOOL_TEST", "tru")
    with pytest.raises(ImproperlyConfigured):
        env_bool("IDENTITY_BOOL_TEST")
    monkeypatch.setenv("IDENTITY_HOST_TEST", " localhost , 127.0.0.1,,localhost ")
    assert env_list("IDENTITY_HOST_TEST") == ["localhost", "127.0.0.1"]


def test_forwarding_headers_only_trusted_from_known_proxy(settings):
    settings.TRUSTED_PROXY_CIDRS = ["172.30.88.0/24"]
    request = RequestFactory().get(
        "/", REMOTE_ADDR="203.0.113.20", HTTP_X_REAL_IP="198.51.100.4", HTTP_X_FORWARDED_FOR="198.51.100.5"
    )
    assert client_ip(request) == "203.0.113.20"
    request.META["REMOTE_ADDR"] = "172.30.88.3"
    assert client_ip(request) == "198.51.100.4"
    request.META["HTTP_X_REAL_IP"] = "198.51.100.4, 1.2.3.4"
    assert client_ip(request) == "172.30.88.3"


def test_username_attack_cannot_block_other_client_or_password_change(owner, monkeypatch):
    now = timezone.now()
    monkeypatch.setattr(auth_security.timezone, "now", lambda: now)
    attacker = RequestFactory().post("/", REMOTE_ADDR="203.0.113.1")
    legitimate = RequestFactory().post("/", REMOTE_ADDR="203.0.113.2")
    for _ in range(6):
        login_budget(attacker, owner.user.username)
    with pytest.raises(KernelError) as exc:
        login_budget(attacker, owner.user.username)
    assert exc.value.params == {"retry_after": 1}
    login_budget(legitimate, owner.user.username)
    authenticated = request_for(owner.user)
    authenticated.session.save()
    password_budget(authenticated, owner.user)
    registration_budget(attacker)
    assert LoginThrottle.objects.count() == 4


def test_backoff_denials_do_not_extend_delay_and_delay_is_bounded(owner, monkeypatch):
    start = timezone.now()
    now = [start]
    monkeypatch.setattr(auth_security.timezone, "now", lambda: now[0])
    request = RequestFactory().post("/", REMOTE_ADDR="203.0.113.1")
    key = None
    for _ in range(6):
        key = login_budget(request, "owner")
    for _ in range(10):
        with pytest.raises(KernelError):
            login_budget(request, "owner")
    assert LoginThrottle.objects.get(pk=key).next_allowed_at == start + timedelta(seconds=1)
    for _ in range(10):
        now[0] = LoginThrottle.objects.get(pk=key).next_allowed_at
        login_budget(request, "owner")
    assert LoginThrottle.objects.get(pk=key).next_allowed_at - now[0] == timedelta(seconds=60)


def test_household_defaults_and_personal_language_resolution(owner, settings):
    settings.HOUSEHOLD_LOCALES = ["en", "ru", "ky"]
    settings.HOUSEHOLD_DEFAULT_LOCALE = "ru"
    settings.HOUSEHOLD_DEFAULT_TIMEZONE = "Asia/Bishkek"
    settings.HOUSEHOLD_DEFAULT_CURRENCY = "KGS"
    second = create_household(owner.user, "New home")
    assert (second.household.locale, second.household.timezone, second.household.currency) == (
        "ru",
        "Asia/Bishkek",
        "KGS",
    )
    assert resolve_locale(second, requested="en") == "ru"
    preference = UserPreference.objects.create(user=owner.user, locale="ky")
    assert resolve_locale(second, requested="en") == "ky"
    preference.locale = ""
    preference.save()
    assert resolve_locale(second) == "ru"
    # Removed/unsupported historic language choices cannot force a hidden locale.
    preference.locale = "xx"
    preference.save()
    assert resolve_locale(second, requested="xx") == "ru"


@pytest.mark.parametrize(
    "validator,value,code",
    [
        (validate_locale, "xx", "invalid_locale"),
        (validate_timezone, "Mars/Olympus", "invalid_timezone"),
        (validate_currency, "ZZZ", "invalid_currency"),
    ],
)
def test_invalid_display_metadata_fails_closed(validator, value, code):
    with pytest.raises(KernelError) as exc:
        validator(value)
    assert exc.value.code == code


def test_anonymous_session_exposes_localization_config(db):
    from django.contrib.auth.models import AnonymousUser

    request = request_for(AnonymousUser())
    request.META["HTTP_ACCEPT_LANGUAGE"] = "ru-RU, en;q=0.8"
    result = session.__wrapped__(request)
    assert result["authenticated"] is False
    assert result["resolved_locale"] == "ru"
    assert result["config"]["locales"] == ["en", "ru"]


def test_shared_async_db_helper_closes_connections_on_success_and_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "close_old_connections", lambda: calls.append("close"))
    assert asyncio.run(db.run_db(lambda: "result")) == "result"
    assert calls == ["close", "close"]

    def broken():
        raise ValueError("test failure")

    with pytest.raises(ValueError):
        asyncio.run(db.run_db(broken))
    assert calls == ["close"] * 4
