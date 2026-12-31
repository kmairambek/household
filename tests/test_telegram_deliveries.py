"""Dispatch-time authority, bounded retries, private payload cleanup and cadence."""

import asyncio
import json
import uuid
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import Mock

import httpx
import pytest
from django.db import transaction
from django.utils import timezone
from test_telegram_identity import linked, telegram_settings  # noqa: F401
from test_workflows import seed

from household.kernel import KernelError
from household.lifecycle import RETENTION, purge_deleted_households
from household.models import (
    Household,
    Notification,
    NotificationDelivery,
    Resource,
    TelegramChat,
    TelegramChatRoute,
    TelegramLinkToken,
    TelegramMessage,
    TelegramUpdate,
)
from household.telegram_api import queue_identity
from household.telegram_auth import encrypt, new_token
from household.telegram_client import TelegramError, api_call, download_audio
from household.telegram_deliveries import (
    deliver_telegram,
    enqueue_digests,
    send_identity,
    send_tenant,
)
from household.workflows import run_for_member


@pytest.fixture(autouse=True)
def noon(monkeypatch, owner):
    now = datetime(2026, 9, 7, 12, tzinfo=dt_timezone.utc)
    owner.household.timezone = "UTC"
    owner.household.save(update_fields=["timezone"])
    monkeypatch.setattr(timezone, "now", lambda: now)
    return now


@pytest.fixture
def sent(monkeypatch):
    items = []

    async def send(chat_id, payload):
        items.append((chat_id, payload))
        return True

    monkeypatch.setattr("household.telegram_deliveries.send_message", send)
    monkeypatch.setattr("household.telegram_deliveries.pace", lambda chat_id: None)
    return items


def reminder(owner, *, records=1):
    account = linked(owner)
    account.language_code = "en"
    account.save()
    seed(owner, records=records)
    run_for_member(owner, date(2026, 9, 7))
    return account, NotificationDelivery.objects.filter(channel="telegram_dm").first()


def claim(row):
    row.status, row.lease, row.attempts = "sending", uuid.uuid4(), row.attempts + 1
    row.save()
    return row


def send_row(row):
    claim(row)
    with asyncio.Runner() as runner:
        return send_tenant(row.pk, row.household_id, row.lease, runner)


def identity(owner, account, key):
    queue_identity(
        account.telegram_id, account.dm_chat_id, "Identity fixture", user=owner.user, event_key=key
    )
    row = TelegramMessage.objects.get(event_key=key)
    # The model field captured timezone.now at import; align its callable default
    # with this module's frozen clock so dispatch eligibility does not depend on
    # the calendar date when the suite runs.
    row.available_at = timezone.now()
    row.save(update_fields=["available_at"])
    return row


def test_reminder_outbox_rolls_back_with_notification_and_deduplicates(owner, sent):
    account = linked(owner)
    seed(owner)
    with pytest.raises(RuntimeError), transaction.atomic():
        assert run_for_member(owner, date(2026, 9, 7)) == 1
        assert NotificationDelivery.objects.count() == 1
        raise RuntimeError("rollback fixture")
    assert not Notification.objects.exists() and not NotificationDelivery.objects.exists()
    assert run_for_member(owner, date(2026, 9, 7)) == 1
    assert run_for_member(owner, date(2026, 9, 7)) == 0
    assert deliver_telegram(limit=2) == 1
    assert sent[0][0] == account.telegram_id
    assert NotificationDelivery.objects.get().status == "delivered"
    assert deliver_telegram(limit=2) == 0


@pytest.mark.parametrize("change", ["archive", "mute", "removed", "deleted"])
def test_dispatch_rechecks_access_and_current_notification_preferences(owner, sent, change):
    account, row = reminder(owner)
    if change == "archive":
        Resource.objects.filter(kind="record").update(archived=True)
    elif change == "mute":
        account.notifications_enabled = False
        account.save()
    elif change == "removed":
        owner.is_active = False
        owner.save()
    else:
        owner.household.deleted_at = timezone.now()
        owner.household.save()
    assert send_row(row) == 0
    row.refresh_from_db()
    assert row.status == "cancelled" and not sent and not row.payload_encrypted


def test_group_digest_has_private_counts_and_only_regular_url_buttons(owner, sent):
    reminder(owner, records=2)
    secret = Resource.objects.get(kind="record", key="row_1")
    secret.body["visibility"] = "private"
    secret.body["data"]["title"] = "A confidential title"
    secret.save()
    chat = TelegramChat.objects.create(household=owner.household, bound_by=owner, chat_id=-101, kind="group")
    enqueue_digests()
    enqueue_digests()
    row = NotificationDelivery.objects.get(binding=chat, channel="telegram_chat")
    assert send_row(row) == 1
    payload = sent[0][1]
    assert "Item 0" in payload["text"] and "A confidential title" not in json.dumps(payload)
    assert "1 private" in payload["text"]
    assert all("url" in button and "web_app" not in button for line in payload["buttons"] for button in line)
    assert row.payload == {"date": "2026-09-07"}


def test_quiet_hours_are_rechecked_after_claim_and_settings_change(owner, sent, noon):
    reminder(owner)
    chat = TelegramChat.objects.create(household=owner.household, bound_by=owner, chat_id=-102, kind="group")
    enqueue_digests()
    row = claim(NotificationDelivery.objects.get(binding=chat))
    chat.quiet_start, chat.quiet_end = 11, 14
    chat.save()
    with asyncio.Runner() as runner:
        assert send_tenant(row.pk, row.household_id, row.lease, runner) == 0
    row.refresh_from_db()
    assert row.status == "retry" and row.attempts == 0
    assert row.available_at == noon + timedelta(hours=2) and not sent


def test_retry_after_then_six_attempt_limit_erases_sensitive_payload(owner, monkeypatch):
    account, row = reminder(owner)
    row.channel, row.payload = "telegram_reply", {"role": owner.role, "account_id": account.pk}
    row.payload_encrypted = encrypt({"text": "Private reply"})
    row.save()
    monkeypatch.setattr("household.telegram_deliveries.pace", lambda chat_id: None)

    async def unavailable(*args):
        raise TelegramError(429, 900)

    monkeypatch.setattr("household.telegram_deliveries.send_message", unavailable)
    assert send_row(row) == 0
    row.refresh_from_db()
    assert row.status == "retry" and row.available_at >= timezone.now() + timedelta(seconds=900)
    row.attempts = 5
    assert send_row(row) == 0
    row.refresh_from_db()
    assert row.status == "failed" and row.payload_encrypted == "" and row.response_status == 429


def test_blocked_bot_clears_dm_and_cancels_delivery(owner, monkeypatch):
    account, row = reminder(owner)
    monkeypatch.setattr("household.telegram_deliveries.pace", lambda chat_id: None)

    async def blocked(*args):
        raise TelegramError(403)

    monkeypatch.setattr("household.telegram_deliveries.send_message", blocked)
    assert send_row(row) == 0
    account.refresh_from_db()
    row.refresh_from_db()
    assert account.dm_chat_id is None and row.status == "cancelled"


@pytest.mark.parametrize("kind", ["identity", "tenant"])
def test_invalid_encrypted_payload_is_terminal_not_pacing_retry(owner, sent, kind):
    account, row = reminder(owner)
    if kind == "identity":
        row = identity(owner, account, "invalid-cipher")
        row.payload_encrypted = "ciphertext-from-a-different-key"
        claim(row)
        with asyncio.Runner() as runner:
            assert send_identity(row.pk, row.lease, runner) == 0
    else:
        row.channel, row.payload = "telegram_reply", {"role": owner.role, "account_id": account.pk}
        row.payload_encrypted = "ciphertext-from-a-different-key"
        assert send_row(row) == 0
    row.refresh_from_db()
    assert row.status in {"failed", "cancelled"} and row.payload_encrypted == "" and not sent


def test_identity_backlog_cannot_starve_tenant_deliveries(owner, sent):
    account, row = reminder(owner)
    for i in range(5):
        identity(owner, account, f"backlog:{i}")
    assert deliver_telegram(limit=2) == 2
    row.refresh_from_db()
    assert row.status == "delivered"
    assert TelegramMessage.objects.filter(status="pending").count() == 4


def test_disabled_telegram_still_prunes_ciphertext_without_network(owner, settings, monkeypatch):
    from household import telegram_worker

    account = linked(owner)
    _, token = new_token("voice", user=owner.user, payload={"text": "Expired transcript"})
    TelegramLinkToken.objects.filter(pk=token.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    row = identity(owner, account, "expired")
    TelegramMessage.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    inbox = TelegramUpdate.objects.create(update_id=900, payload_encrypted=encrypt({"text": "old"}))
    TelegramUpdate.objects.filter(pk=inbox.pk).update(received_at=timezone.now() - timedelta(days=2))
    network = Mock(side_effect=AssertionError("disabled mode must not contact Telegram"))
    monkeypatch.setattr(telegram_worker, "poll_updates", network)
    monkeypatch.setattr(telegram_worker, "process_updates", network)
    monkeypatch.setattr(telegram_worker, "deliver_telegram", network)
    settings.TELEGRAM_MODE = "off"
    assert telegram_worker.telegram_cycle() == (0, False)
    for item in [token, row, inbox]:
        item.refresh_from_db()
        assert item.payload_encrypted == ""
    assert row.status == "cancelled" and inbox.status == "failed"
    network.assert_not_called()


def test_expired_household_with_protected_chat_binding_is_purgeable(owner, another_home):
    _, row = reminder(owner)
    chat = TelegramChat.objects.create(household=owner.household, bound_by=owner, chat_id=-103, kind="group")
    TelegramChatRoute.objects.create(chat_id=chat.chat_id, household=owner.household)
    row.binding = chat
    row.save()
    owner.household.deleted_at = timezone.now() - RETENTION - timedelta(seconds=1)
    owner.household.save()
    assert purge_deleted_households() == 1
    assert not Household.objects.filter(pk=owner.household_id).exists()
    assert not TelegramChat.objects.exists() and not TelegramChatRoute.objects.exists()
    assert not NotificationDelivery.objects.exists()
    assert Household.objects.filter(pk=another_home.household_id).exists()


def test_worker_elapsed_cadence_survives_slow_units_and_keeps_independent_work(monkeypatch):
    from household.management.commands import run_worker

    clock, calls = [1000.0], []
    monkeypatch.setattr(run_worker.time, "monotonic", lambda: clock[0])
    for name in ["close_old_connections", "progress", "capture_error", "touch_worker_heartbeat"]:
        monkeypatch.setattr(run_worker, name, Mock())
    monkeypatch.setattr(run_worker, "run_due", lambda: calls.append("reminders") or 0)
    monkeypatch.setattr(run_worker, "deliver_webhooks", lambda **kwargs: 0)
    monkeypatch.setattr(run_worker, "purge_households", lambda: calls.append("purge") or 0)
    monkeypatch.setattr(run_worker, "call_command", lambda *args, **kwargs: calls.append("cleanup"))

    def telegram():
        clock[0] += 180  # One bounded voice/model unit, not six cycles.
        return 0, False

    monkeypatch.setattr(run_worker, "telegram_cycle", telegram)
    schedule = run_worker.WorkerSchedule()
    assert run_worker.worker_cycle(0, schedule=schedule)
    assert run_worker.worker_cycle(1, schedule=schedule)
    assert calls.count("reminders") == 2 and calls.count("purge") == calls.count("cleanup") == 1
    clock[0] += 86400
    assert run_worker.worker_cycle(2, schedule=schedule)
    assert calls.count("purge") == calls.count("cleanup") == 2
    monkeypatch.setattr(run_worker, "run_due", Mock(side_effect=KernelError("fixture", "private", 503)))
    assert run_worker.worker_cycle(3, once=True, schedule=schedule) is False
    assert calls.count("purge") == calls.count("cleanup") == 3


@pytest.mark.parametrize(
    "case", ["redirect", "oversize", "bad_json", "rate_limit", "bad_path", "bad_parameters"]
)
def test_telegram_transport_rejects_untrusted_or_unbounded_responses(monkeypatch, case):
    original, requests = httpx.AsyncClient, []

    def handler(request):
        requests.append(request)
        if case == "redirect":
            return httpx.Response(302, headers={"Location": "https://attacker.example"})
        if case == "oversize":
            return httpx.Response(200, content=b"x" * (1024 * 1024 + 1))
        if case == "bad_json":
            return httpx.Response(200, text="not JSON")
        if case == "bad_parameters":
            return httpx.Response(429, json={"ok": False, "parameters": []})
        if case == "rate_limit":
            return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 42}})
        return httpx.Response(
            200, json={"ok": True, "result": {"file_path": "voice/../secret", "file_size": 1}}
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs)
    )
    with pytest.raises(TelegramError) as error:
        asyncio.run(download_audio("fixture") if case == "bad_path" else api_call("getMe"))
    assert len(requests) == 1 and requests[0].url.host == "api.telegram.org"
    assert "bot" not in str(error.value) and "secret" not in str(error.value)
    if case == "rate_limit":
        assert error.value.retry_after == 42


@pytest.mark.parametrize("kind", ["identity", "tenant"])
def test_decryptable_but_malformed_payload_is_terminal(owner, monkeypatch, kind):
    account, row = reminder(owner)
    network = Mock(side_effect=AssertionError("malformed payload must not reach Telegram"))
    monkeypatch.setattr("household.telegram_client.api_call", network)
    monkeypatch.setattr("household.telegram_deliveries.pace", lambda chat_id: None)
    if kind == "identity":
        row = identity(owner, account, "malformed-content")
        row.payload_encrypted = encrypt({"missing": "text"})
        claim(row)
        with asyncio.Runner() as runner:
            assert send_identity(row.pk, row.lease, runner) == 0
    else:
        row.channel, row.payload = "telegram_reply", {"role": owner.role, "account_id": account.pk}
        row.payload_encrypted = encrypt(["wrong shape"])
        assert send_row(row) == 0
    row.refresh_from_db()
    assert row.status == "failed" and row.payload_encrypted == "" and row.last_error == "invalid_payload"
    network.assert_not_called()
