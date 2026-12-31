"""Operator setup talks only to a mocked official Bot API; no real bot is configured."""

import io
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from telegram_fixtures import BOT_TOKEN, WEBHOOK_SECRET

from household.management.commands import telegram_setup
from household.telegram_client import TelegramError


@pytest.fixture
def setup_bot(settings, monkeypatch):
    settings.TELEGRAM_MODE = "webhook"
    settings.TELEGRAM_BOT_TOKEN = BOT_TOKEN
    settings.TELEGRAM_BOT_USERNAME = "household_fixture_bot"
    settings.TELEGRAM_WEBHOOK_SECRET = WEBHOOK_SECRET
    settings.SITE_URL = "https://family.example.com"
    state = {
        "calls": [],
        "bot": {
            "id": 123456789,
            "is_bot": True,
            "username": "household_fixture_bot",
            "can_join_groups": True,
        },
        "webhook": {"url": "https://family.example.com/api/telegram/webhook", "pending_update_count": 3},
    }

    async def api(method, data=None):
        state["calls"].append((method, data))
        if state.get("fail"):
            raise TelegramError(401)
        return state["bot"] if method == "getMe" else state["webhook"] if method == "getWebhookInfo" else True

    monkeypatch.setattr(telegram_setup, "api_call", api)
    return state


def command(*args):
    out = io.StringIO()
    call_command("telegram_setup", *args, stdout=out)
    return json.loads(out.getvalue())


def test_setup_configures_secret_allowlist_locales_and_public_mini_app(setup_bot):
    result = command()
    assert result["status"] == "webhook_configured"
    calls = setup_bot["calls"]
    webhook = next(data for method, data in calls if method == "setWebhook")
    assert webhook["secret_token"] == WEBHOOK_SECRET and webhook["drop_pending_updates"] is False
    assert webhook["allowed_updates"] == ["message", "callback_query", "my_chat_member"]
    locales = [data["language_code"] for method, data in calls if method == "setMyCommands"]
    assert locales == ["", "en", "ru"]
    menu = next(data for method, data in calls if method == "setChatMenuButton")
    assert menu["menu_button"]["web_app"]["url"] == "https://family.example.com/tg"
    assert BOT_TOKEN not in json.dumps(result) and WEBHOOK_SECRET not in json.dumps(result)


def test_check_is_read_only_and_redacts_telegram_diagnostics(setup_bot):
    setup_bot["webhook"].update(last_error_date=1700000000, last_error_message="secret=" + WEBHOOK_SECRET)
    result = command("--check")
    assert [method for method, _ in setup_bot["calls"]] == ["getMe", "getWebhookInfo"]
    assert result["pending_updates"] == 3 and result["has_delivery_error"] is True
    assert WEBHOOK_SECRET not in json.dumps(result)


@pytest.mark.parametrize("kind", ["username", "privacy", "groups", "webhook", "network"])
def test_setup_rejects_wrong_identity_unsafe_privacy_and_mismatched_check(setup_bot, kind):
    if kind == "username":
        setup_bot["bot"]["username"] = "some_other_bot"
    elif kind == "privacy":
        setup_bot["bot"]["can_read_all_group_messages"] = True
    elif kind == "groups":
        setup_bot["bot"]["can_join_groups"] = False
    elif kind == "webhook":
        setup_bot["webhook"]["url"] = "https://some-other-installation.example/webhook"
    else:
        setup_bot["fail"] = True
    with pytest.raises(CommandError) as error:
        command("--check")
    assert BOT_TOKEN not in str(error.value) and WEBHOOK_SECRET not in str(error.value)
    assert all(method in {"getMe", "getWebhookInfo"} for method, _ in setup_bot["calls"])


def test_polling_removes_webhook_and_omits_local_http_app_menu(setup_bot, settings):
    settings.TELEGRAM_MODE, settings.SITE_URL = "polling", "http://localhost:8088"
    result = command()
    assert result["status"] == "webhook_deleted" and result["mini_app_url"] is None
    assert ("deleteWebhook", {"drop_pending_updates": False}) in setup_bot["calls"]
    assert ("setChatMenuButton", {"menu_button": {"type": "commands"}}) in setup_bot["calls"]
    setup_bot["calls"].clear()
    # Removing an unsafe/broken group configuration must remain possible.
    setup_bot["bot"].update(can_read_all_group_messages=True, can_join_groups=False)
    command("--delete", "--drop-pending")
    assert setup_bot["calls"][-1] == ("deleteWebhook", {"drop_pending_updates": True})
    assert len(setup_bot["calls"]) == 3


def test_read_only_check_cannot_discard_pending_updates(setup_bot):
    with pytest.raises(CommandError):
        command("--check", "--drop-pending")
    assert setup_bot["calls"] == []
