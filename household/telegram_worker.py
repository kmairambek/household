"""Bounded work units and honest progress markers, without a keepalive timer."""

from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from .models import (
    DeviceSession,
    TelegramLinkToken,
    TelegramMessage,
    TelegramRate,
    TelegramUpdate,
    WorkerHeartbeat,
)
from .observability import log_event
from .telegram_auth import enabled
from .telegram_bot import poll_updates, process_updates
from .telegram_deliveries import deliver_telegram, enqueue_digests


def progress():
    now = timezone.now()
    WorkerHeartbeat.objects.update_or_create(key="worker", defaults={"last_cycle_at": now})
    Path(settings.WORKER_HEARTBEAT_PATH).touch()


def prune():
    now = timezone.now()
    TelegramLinkToken.objects.filter(expires_at__lte=now).update(payload_encrypted="", used_at=now)
    TelegramLinkToken.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    TelegramMessage.objects.filter(expires_at__lte=now).exclude(
        status__in=["delivered", "failed", "cancelled"]
    ).update(status="cancelled", payload_encrypted="")
    TelegramMessage.objects.filter(created_at__lt=now - timedelta(days=1)).delete()
    TelegramUpdate.objects.filter(received_at__lt=now - timedelta(days=1)).exclude(
        status__in=["done", "failed"]
    ).update(payload_encrypted="", status="failed")
    TelegramUpdate.objects.filter(received_at__lt=now - timedelta(days=7)).delete()
    TelegramRate.objects.filter(window_start__lt=now - timedelta(days=1)).delete()
    DeviceSession.objects.filter(channel="telegram", expires_at__lt=now - timedelta(days=7)).delete()


def telegram_cycle():
    if not enabled():
        prune()
        return 0, False
    delivered, failed = 0, False
    # Longest unit is a 20s bounded download plus 155s transcription. The 210s
    # health threshold permits it, while a stalled unit receives no heartbeat.
    tasks = [
        poll_updates,
        lambda: process_updates(limit=1),
        lambda: enqueue_digests(limit=20),
        lambda: deliver_telegram(limit=2),
        prune,
    ]
    for index, task in enumerate(tasks):
        close_old_connections()
        try:
            result = task()
            if index == 3:
                delivered = result
        except Exception:
            failed = True
            log_event("telegram_cycle_failed", source="telegram", status=500)
        # This records a completed work unit, including a handled delivery error,
        # after proving DB availability. It cannot mask a hung in-flight call.
        progress()
        close_old_connections()
    return delivered, failed
