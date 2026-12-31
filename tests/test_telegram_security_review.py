"""Adversarial channel revocation and dispatch-time privacy checks; no network."""

import asyncio
import json
import uuid
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from django.db import transaction
from django.utils import timezone
from telegram_fixtures import BOT_TOKEN
from test_workflows import seed

from household.accounts import revoke_device_sessions
from household.agent import read_for_agent, run_turn
from household.kernel import KernelError
from household.models import (
    AgentTurn,
    ChangeSet,
    DeviceSession,
    Household,
    Member,
    Notification,
    NotificationDelivery,
    Resource,
    TelegramAccount,
    TelegramChat,
    TelegramLinkToken,
    TelegramMessage,
    TelegramUpdate,
)
from household.telegram_auth import decrypt
from household.telegram_bot import capture_update, process_one, queue_reply, voice_review
from household.telegram_deliveries import reminder_view, send_identity, tenant_payload
from household.telegram_lifecycle import revoke_telegram
from household.workflows import run_for_member
from household_sdk.contracts import Query


@pytest.fixture(autouse=True)
def channel_settings(settings):
    settings.TELEGRAM_MODE = "polling"
    settings.TELEGRAM_BOT_TOKEN = BOT_TOKEN
    settings.TELEGRAM_BOT_USERNAME = "household_fixture_bot"
    settings.SITE_URL = "https://household.example"
    settings.AI_PROVIDER = "local"
    settings.AI_MODEL = "test-model"


def link(owner):
    return TelegramAccount.objects.create(
        user=owner.user,
        telegram_id=987654321,
        dm_chat_id=987654321,
        active_household=owner.household,
    )


def capture(account, text, *, update_id=501, group=False):
    data = {
        "update_id": update_id,
        "message": {
            "from": {"id": account.telegram_id, "is_bot": False},
            "chat": {
                "id": -987654321 if group else account.telegram_id,
                "type": "group" if group else "private",
            },
            "text": text,
        },
    }
    assert capture_update(data)
    return TelegramUpdate.objects.get(pk=update_id)


@pytest.mark.parametrize("change", ["unlink", "relink", "blocked_dm"])
def test_channel_change_while_model_runs_cannot_commit(owner, change):
    account = link(owner)

    def model(*args):
        if change == "blocked_dm":
            TelegramAccount.objects.filter(pk=account.pk).update(dm_chat_id=None)
        else:
            with transaction.atomic():
                revoke_telegram(owner.user)
                if change == "relink":
                    assert link(owner).pk != account.pk
        return json.dumps(
            {"summary": "Changed the theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}
        )

    with patch("household.agent.call_model", side_effect=model) as provider:
        with pytest.raises(KernelError) as error:
            run_turn(
                owner,
                "Use dark mode",
                "revoked-during-planner",
                source="telegram",
                telegram_account_id=account.pk,
            )
    assert error.value.code == "channel_revoked"
    assert provider.call_count == 1
    assert ChangeSet.objects.count() == Resource.objects.count() == 0
    assert AgentTurn.objects.get().status == "failed"


def test_revoked_channel_cannot_read_records(owner):
    account = link(owner)
    seed(owner)
    with transaction.atomic():
        revoke_telegram(owner.user)
    with patch("household.agent.query_rows") as query:
        with pytest.raises(KernelError) as error:
            read_for_agent(owner, [Query(type_key="item")], telegram_account_id=account.pk)
    assert error.value.code == "channel_revoked"
    query.assert_not_called()


@pytest.mark.parametrize(
    "channel, change",
    [
        ("telegram", "revoke"),
        ("telegram", "unlink"),
        ("telegram", "expire"),
        ("telegram", "password"),
        ("browser", "revoke"),
    ],
)
def test_http_device_revocation_during_planning_prevents_commit(owner, channel, change):
    link(owner)
    device = DeviceSession.objects.create(
        user=owner.user,
        key_hash="b" * 64,
        label="Fixture device",
        channel=channel,
        auth_hash=owner.user.get_session_auth_hash(),
        expires_at=timezone.now() + timedelta(hours=1),
    )

    def model(*args):
        if change == "revoke":
            revoke_device_sessions(owner.user, DeviceSession.objects.filter(pk=device.pk))
        elif change == "unlink":
            with transaction.atomic():
                revoke_telegram(owner.user)
        elif change == "expire":
            DeviceSession.objects.filter(pk=device.pk).update(
                expires_at=timezone.now() - timedelta(seconds=1)
            )
        else:
            owner.user.set_password("Another-fixture-password!42")
            owner.user.save(update_fields=["password"])
        return json.dumps(
            {"summary": "Changed the theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}
        )

    with patch("household.agent.call_model", side_effect=model) as provider:
        with pytest.raises(KernelError) as error:
            run_turn(owner, "Use dark mode", "http-device-revoked", device_session_id=device.pk)
    assert error.value.code == "session_revoked"
    assert provider.call_count == 1
    assert not ChangeSet.objects.exists()
    assert not Resource.objects.exists()


def test_live_mini_app_turn_does_not_require_bot_dm(owner):
    account = link(owner)
    account.dm_chat_id = None
    account.save(update_fields=["dm_chat_id"])
    device = DeviceSession.objects.create(
        user=owner.user,
        key_hash="c" * 64,
        label="Mini App",
        channel="telegram",
        auth_hash=owner.user.get_session_auth_hash(),
        expires_at=timezone.now() + timedelta(hours=1),
    )
    plan = {"summary": "Changed the theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}
    with patch("household.agent.call_model", return_value=json.dumps(plan)):
        result = run_turn(owner, "Use dark mode", "mini-app-without-dm", device_session_id=device.pk)
    assert result["change"]["version"] == 1


def test_revoked_http_device_cannot_read_records(owner):
    seed(owner)
    device = DeviceSession.objects.create(
        user=owner.user,
        key_hash="d" * 64,
        label="Browser",
        revoked_at=timezone.now(),
    )
    with patch("household.agent.query_rows") as query:
        with pytest.raises(KernelError) as error:
            read_for_agent(owner, [Query(type_key="item")], device_session_id=device.pk)
    assert error.value.code == "session_revoked"
    query.assert_not_called()


def test_relinked_identity_cannot_execute_a_previously_captured_command(owner):
    account = link(owner)
    update = capture(account, "Use dark mode")
    assert update.actor_context["telegram_account_id"] == account.pk
    with transaction.atomic():
        revoke_telegram(owner.user)
        assert link(owner).pk != account.pk
    with patch("household.agent.call_model") as provider:
        with pytest.raises(KernelError) as error:
            process_one(update, None)
    assert error.value.code == "channel_revoked"
    provider.assert_not_called()
    assert not ChangeSet.objects.exists()


@pytest.mark.parametrize("change", ["none", "unlink", "relink"])
def test_voice_transcription_rechecks_original_connection_before_issuing_run_token(owner, settings, change):
    settings.SPEECH_BASE_URL = "http://speech.fixture"
    account = link(owner)
    update = capture(account, "")

    def transcribe(*args, **kwargs):
        if change != "none":
            with transaction.atomic():
                revoke_telegram(owner.user)
                if change == "relink":
                    assert link(owner).pk != account.pk
        return {"text": "Use dark mode"}

    with (
        patch("household.telegram_bot.download_audio", new=Mock(return_value=b"fixture audio")),
        patch("household.speech.transcribe_audio", new=Mock(side_effect=transcribe)),
    ):
        args = (
            update,
            account,
            {"file_size": 100, "duration": 3, "file_id": "fixture-audio"},
            SimpleNamespace(run=lambda result: result),
        )
        if change == "none":
            voice_review(*args)
            token = TelegramLinkToken.objects.get(purpose="voice")
            assert decrypt(token.payload_encrypted)["account_id"] == account.pk
            assert TelegramMessage.objects.count() == 1
        else:
            with pytest.raises(KernelError) as error:
                voice_review(*args)
            assert error.value.code == "channel_revoked"
            assert not TelegramLinkToken.objects.exists()
            assert not TelegramMessage.objects.exists()
    assert not ChangeSet.objects.exists()


@pytest.mark.parametrize("relink_at", ["before_queue", "before_delivery"])
def test_reply_cannot_be_rerouted_to_relinked_account(owner, relink_at):
    account = link(owner)
    update = capture(account, "Show my items")
    if relink_at == "before_delivery":
        queue_reply(update, owner, "Original reply", telegram_account_id=account.pk)
        row = NotificationDelivery.objects.get(channel="telegram_reply")
        assert tenant_payload(row, owner.household)["text"] == "Original reply"
    with transaction.atomic():
        revoke_telegram(owner.user)
        assert link(owner).pk != account.pk
    if relink_at == "before_queue":
        with pytest.raises(KernelError) as error:
            queue_reply(update, owner, "Original reply", telegram_account_id=account.pk)
        assert error.value.code == "channel_revoked"
        assert not NotificationDelivery.objects.exists()
    else:
        assert tenant_payload(row, owner.household) is None


@pytest.mark.parametrize("access_change", ["removed", "deleted"])
def test_queued_household_menu_renders_only_current_memberships(owner, access_change):
    account = link(owner)
    owner.household.name = "Former confidential household"
    owner.household.save(update_fields=["name"])
    current = Household.objects.create(name="Currently accessible home")
    Member.objects.create(user=owner.user, household=current, role="member")
    process_one(capture(account, "/households"), None)
    row = TelegramMessage.objects.get()
    assert "Former confidential household" not in json.dumps(decrypt(row.payload_encrypted))
    if access_change == "removed":
        Member.objects.filter(pk=owner.pk).update(is_active=False)
    else:
        Household.objects.filter(pk=owner.household_id).update(deleted_at=timezone.now())
    row.status, row.lease = "sending", uuid.uuid4()
    row.save(update_fields=["status", "lease"])
    with patch("household.telegram_deliveries.send_message", new_callable=AsyncMock) as send:
        with asyncio.Runner() as runner:
            assert send_identity(row.pk, row.lease, runner) == 1
    sent = json.dumps(send.await_args.args[1])
    assert "Currently accessible home" in sent
    assert "Former confidential household" not in sent
    assert str(owner.household_id) not in sent
    row.refresh_from_db()
    assert row.payload_encrypted == ""


@pytest.mark.parametrize("date_policy", [{"read": "adults"}, {"sealed": True}])
def test_group_digest_does_not_name_public_record_with_private_due_date(owner, date_policy):
    seed(owner)
    typ = Resource.objects.get(kind="type", key="item")
    typ.body["fields"][1].update(date_policy)
    typ.save(update_fields=["body"])
    assert run_for_member(owner, date(2026, 9, 7)) == 1
    note = Notification.objects.get(recipient=owner)
    assert reminder_view(note, owner)["public"] is False
    binding = TelegramChat.objects.create(
        household=owner.household, chat_id=-987654321, kind="group", bound_by=owner
    )
    row = NotificationDelivery.objects.create(
        household=owner.household,
        binding=binding,
        channel="telegram_chat",
        chat_id=binding.chat_id,
        event_key="private-date-digest",
        payload={"date": "2026-09-07"},
    )
    with patch("household.telegram_deliveries.local_today", return_value=date(2026, 9, 7)):
        payload = tenant_payload(row, owner.household)
    assert "Item 0" not in payload["text"]
    assert "1 private" in payload["text"]


def test_weekly_group_digest_does_not_depend_on_unused_private_date(owner):
    seed(owner, schedule="weekly", weekdays=[0])
    typ = Resource.objects.get(kind="type", key="item")
    typ.body["fields"][1].update(read="adults", sealed=True)
    typ.save(update_fields=["body"])
    assert run_for_member(owner, date(2026, 9, 7)) == 1
    assert reminder_view(Notification.objects.get(recipient=owner), owner)["public"] is True


@pytest.mark.parametrize("command, group", [("/bind", True), ("/unbind", True), ("/mute", False)])
def test_commands_addressed_to_another_bot_are_ignored(owner, command, group):
    account = link(owner)
    update = capture(account, command + "@Unrelated_bot token", group=group)
    with (
        patch("household.telegram_bot.bind_group") as bind,
        patch("household.telegram_bot.unbind_group") as unbind,
    ):
        process_one(update, None)
    bind.assert_not_called()
    unbind.assert_not_called()
    account.refresh_from_db()
    assert account.notifications_enabled
    assert not TelegramMessage.objects.exists()


def test_command_target_matches_this_bot_case_insensitively(owner):
    account = link(owner)
    process_one(capture(account, "/mute@HOUSEHOLD_FIXTURE_BOT"), None)
    account.refresh_from_db()
    assert not account.notifications_enabled
