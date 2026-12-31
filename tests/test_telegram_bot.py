"""Inbox processing, simulator writes and review-before-run voice commands."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from django.utils import timezone
from test_repeats import start
from test_telegram_identity import linked, telegram_settings  # noqa: F401

from household.models import (
    AgentTurn,
    ChangeSet,
    Notification,
    NotificationDelivery,
    Resource,
    TelegramAccount,
    TelegramChat,
    TelegramChatRoute,
    TelegramLinkToken,
    TelegramMessage,
    TelegramUpdate,
)
from household.telegram_auth import decrypt, new_token
from household.telegram_bot import capture_update, poll_updates, process_updates
from household.telegram_deliveries import tenant_payload
from household.workflows import run_for_household


@pytest.fixture
def telegram_transport(monkeypatch):
    calls = []
    original = httpx.AsyncClient

    def handle(request):
        data = json.loads(request.content) if request.content else {}
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append((method, data))
        result = {"status": "member"} if method == "getChatMember" else [] if method == "getUpdates" else True
        if method == "getFile":
            result = {"file_path": "voice/fixture.ogg", "file_size": 4}
        if method == "fixture.ogg":
            return httpx.Response(200, content=b"test")
        return httpx.Response(200, json={"ok": True, "result": result})

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs)
    )
    return calls


def incoming(update_id, account, text="", **extra):
    return {
        "update_id": update_id,
        "message": {
            "from": {"id": account.telegram_id, "first_name": "Fixture"},
            "chat": {"id": account.telegram_id, "type": "private"},
            "text": text,
            **extra,
        },
    }


def test_inbox_is_encrypted_deduplicated_and_start_records_dm(owner, telegram_transport):
    account = linked(owner)
    account.dm_chat_id = None
    account.save()
    update = incoming(1, account, "/start")
    assert capture_update(update) is True
    assert capture_update(update) is False
    row = TelegramUpdate.objects.get(pk=1)
    assert "/start" not in row.payload_encrypted and not telegram_transport
    assert process_updates() == 1
    row.refresh_from_db()
    account.refresh_from_db()
    assert row.status == "done" and row.payload_encrypted == ""
    assert account.dm_chat_id == account.telegram_id
    assert TelegramMessage.objects.filter(user=owner.user).count() == 1


def test_text_uses_simulator_changeset_and_duplicate_never_reexecutes(owner, settings, telegram_transport):
    settings.AI_PROVIDER = "mock"
    settings.HOUSEHOLD_ALLOW_SIMULATOR = True
    account = linked(owner)
    account.language_code = "en"
    account.save()
    payload = incoming(2, account, "Create a reading list")
    capture_update(payload)
    assert process_updates() == 1
    assert ChangeSet.objects.get().source == "telegram"
    assert AgentTurn.objects.get().status == "completed"
    assert Resource.objects.filter(kind="type", key="books").exists()
    reply = NotificationDelivery.objects.get(channel="telegram_reply")
    assert reply.payload_encrypted and reply.payload["role"] == "owner"
    assert capture_update(payload) is False
    assert process_updates() == 0
    assert ChangeSet.objects.count() == 1


def test_voice_requires_same_user_confirmation_then_runs_once(
    owner, settings, monkeypatch, telegram_transport
):
    settings.AI_PROVIDER = "mock"
    settings.HOUSEHOLD_ALLOW_SIMULATOR = True
    settings.SPEECH_BASE_URL = "http://speech:8001"
    account = linked(owner)
    account.language_code = "en"
    account.save()

    async def transcribe(*args, **kwargs):
        return {"text": "Create a reading list", "language": "en", "duration_seconds": 2}

    monkeypatch.setattr("household.speech.transcribe_audio", transcribe)
    capture_update(incoming(3, account, voice={"file_id": "fixture-audio", "file_size": 4, "duration": 2}))
    assert process_updates() == 1
    assert ChangeSet.objects.count() == 0
    review = decrypt(TelegramMessage.objects.get(event_key="update:3").payload_encrypted)
    assert "Create a reading list" in review["text"]
    command = review["buttons"][0][0]["callback_data"]
    callback = {
        "id": "callback-fixture",
        "from": {"id": account.telegram_id},
        "data": command,
        "message": {"chat": {"id": account.telegram_id, "type": "private"}},
    }
    capture_update({"update_id": 4, "callback_query": {**callback, "from": {"id": 111111}}})
    process_updates()
    assert ChangeSet.objects.count() == 0
    capture_update({"update_id": 5, "callback_query": callback})
    process_updates()
    assert ChangeSet.objects.get().source == "telegram"
    assert TelegramLinkToken.objects.get(purpose="voice").used_at is not None
    capture_update({"update_id": 6, "callback_query": callback})
    process_updates()
    assert ChangeSet.objects.count() == 1


def test_group_binding_checks_owner_and_bot_membership_then_unbinds(owner, another_home, telegram_transport):
    account, other = linked(owner), linked(another_home, 11111111)
    code, _ = new_token(
        "bind", value="ABCDEF12", user=owner.user, telegram_id=account.telegram_id, household=owner.household
    )
    chat = {"id": -999, "type": "supergroup", "title": "Family group"}
    payload = incoming(7, other, "/bind " + code)
    payload["message"]["chat"] = chat
    capture_update(payload)
    process_updates()
    assert not TelegramChat.objects.exists()
    payload = incoming(8, account, "/bind " + code)
    payload["message"]["chat"] = chat
    capture_update(payload)
    process_updates()
    assert TelegramChat.objects.get().bound_by_id == owner.pk
    assert TelegramChatRoute.objects.get().household_id == owner.household_id
    assert any(method == "getChatMember" for method, _ in telegram_transport)
    payload = incoming(9, account, "/unbind")
    payload["message"]["chat"] = chat
    capture_update(payload)
    process_updates()
    assert TelegramChat.objects.get().revoked_at is not None
    assert not TelegramChatRoute.objects.exists()


def test_group_and_unlinked_messages_never_execute(owner, telegram_transport):
    account = linked(owner)
    payload = incoming(10, account, "Create a reading list")
    payload["message"]["chat"] = {"id": -888, "type": "group"}
    capture_update(payload)
    process_updates()
    assert not ChangeSet.objects.exists() and not TelegramMessage.objects.exists()
    TelegramAccount.objects.filter(pk=account.pk).delete()
    capture_update(incoming(11, account, "Create a reading list"))
    process_updates()
    assert not ChangeSet.objects.exists()
    assert TelegramMessage.objects.count() == 1


def test_membership_updates_clear_dm_and_group_route(owner, telegram_transport):
    account = linked(owner)
    chat = TelegramChat.objects.create(household=owner.household, bound_by=owner, chat_id=-123, kind="group")
    TelegramChatRoute.objects.create(chat_id=-123, household=owner.household)
    for update_id, chat_id, kind in [(12, account.telegram_id, "private"), (13, -123, "group")]:
        capture_update(
            {
                "update_id": update_id,
                "my_chat_member": {
                    "from": {"id": account.telegram_id},
                    "chat": {"id": chat_id, "type": kind},
                    "new_chat_member": {"status": "kicked"},
                },
            }
        )
    process_updates()
    account.refresh_from_db()
    chat.refresh_from_db()
    assert account.dm_chat_id is None and chat.revoked_at
    assert not TelegramChatRoute.objects.exists()


def test_polling_captures_updates_once_and_skips_long_poll_with_backlog(owner, monkeypatch):
    account = linked(owner)
    data = incoming(15, account, "/help")
    seen = []

    async def polling(method, payload):
        seen.append((method, payload))
        return [data]

    monkeypatch.setattr("household.telegram_bot.api_call", polling)
    assert poll_updates() == 1
    assert poll_updates() == 0
    assert seen[1][1]["offset"] == 16 and seen[1][1]["timeout"] == 0
    assert TelegramUpdate.objects.get(pk=15).payload_encrypted


def test_failed_inbox_has_lease_backoff_and_erases_final_payload(owner, monkeypatch):
    account = linked(owner)
    capture_update(incoming(16, account, "/help"))

    def fail(*args):
        raise RuntimeError("private content must never be logged")

    monkeypatch.setattr("household.telegram_bot.process_one", fail)
    for attempt in range(1, 5):
        assert process_updates() == 1
        row = TelegramUpdate.objects.get(pk=16)
        assert row.attempts == attempt and row.lease is not None
        assert row.last_error == "telegram_processing_failed"
        TelegramUpdate.objects.filter(pk=16).update(available_at=timezone.now() - timedelta(seconds=1))
    assert row.status == "failed" and row.payload_encrypted == ""


def test_the_done_button_moves_a_repeating_reminder_on(owner, another_home, telegram_transport, monkeypatch):
    now = datetime(2026, 1, 5, 23, 30, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    owner.household.timezone = "UTC"
    owner.household.save(update_fields=["timezone"])
    account, other = linked(owner), linked(another_home, 11111111)
    TelegramAccount.objects.update(language_code="en")
    repeat = {"count": 1, "unit": "day", "time": "22:15"}
    start(owner, {"fern": {"last": "2026-01-04"}, "rose": {"last": "2026-01-05"}}, repeat)
    changes = ChangeSet.objects.count()
    assert run_for_household(owner) == 1
    note = Notification.objects.get()
    # Somebody chose quarter past ten, so quiet hours do not hold it back.
    payload = tenant_payload(NotificationDelivery.objects.get(available_at__lte=now), owner.household)
    assert payload["text"] == "Reminder · fern · 2026-01-05 22:15"
    [[button], *_] = payload["buttons"]
    assert button == {"text": "Done", "callback_data": f"done:{note.pk}"}

    seen = []

    def press(number, person):
        chat = {"id": person.telegram_id, "type": "private"}
        query = {"id": "q", "from": {"id": person.telegram_id}, "data": button["callback_data"]}
        capture_update({"update_id": number, "callback_query": {**query, "message": {"chat": chat}}})
        # The column default keeps the real clock, which is later than the one in this test.
        TelegramUpdate.objects.filter(pk=number).update(available_at=now)
        process_updates()
        # Their keys are random, so the new reply is the one that was not there before.
        [*new] = NotificationDelivery.objects.filter(channel="telegram_reply").exclude(pk__in=seen)
        seen.extend(reply.pk for reply in new)
        return [decrypt(reply.payload_encrypted)["text"] for reply in new]

    assert press(20, other) == [] and ChangeSet.objects.count() == changes
    assert press(21, account) == ["Done: fern. Next reminder: 2026-01-06 22:15."]
    assert ChangeSet.objects.count() == changes + 1
    assert ChangeSet.objects.order_by("-version").first().source == "telegram"
    assert press(22, account) == ["This reminder was already done or changed."]
    assert ChangeSet.objects.count() == changes + 1
