"""What the person who runs the server needs to know: states and sizes, never a family's names or data."""

import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from django_bolt import Request

from . import storage
from .accounts import user_for
from .agent import configured_models, listed_models, provider_endpoint
from .attachment_models import FileObject
from .attachments import quota_bytes
from .kernel import KernelError, fail
from .models import Household, TelegramAccount, TelegramUpdate, WorkerHeartbeat

WORKER_SILENT = timedelta(minutes=4)
BACKUP_LATE = timedelta(hours=26)


def models():
    """The local models this installation offers, and which of them the service has."""
    offered = configured_models("local")
    small = settings.AI_SMALL_MODEL
    wanted = list(dict.fromkeys([*offered, *([small] if small else [])]))
    result = {
        "provider": settings.AI_PROVIDER,
        "offered": offered,
        "small": small,
        "missing": [],
        "state": "off",
        "cloud": bool(settings.AI_ALLOW_CLOUD and configured_models("cloud")),
    }
    if not wanted:
        return result
    try:
        with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
            installed = listed_models(client, "local", provider_endpoint("local"))
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KernelError):
        return {**result, "state": "unavailable"}
    missing = [name for name in wanted if name not in installed and name + ":latest" not in installed]
    return {**result, "missing": missing, "state": "incomplete" if missing else "ok"}


def speech():
    if not settings.SPEECH_BASE_URL:
        return {"state": "off", "model": ""}
    try:
        # Whatever it is asked, the speech service says whether its model is loaded.
        ready = httpx.get(settings.SPEECH_BASE_URL, timeout=3, trust_env=False).json()["ready"] is True
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        ready = False
    return {"state": "ok" if ready else "unavailable", "model": settings.SPEECH_MODEL}


def scanner():
    if not settings.ATTACHMENTS_ENABLED:
        return "off"
    if settings.FILE_SCANNER == "off":
        return "unchecked"
    return "ok" if storage.scanner_ready() else "unavailable"


def moment(value):
    return value.isoformat() if value else None


def running(key, longest):
    """How a background service is doing, from the row it writes after every round."""
    row, now = WorkerHeartbeat.objects.filter(key=key).first(), timezone.now()
    if row is None:
        return {"state": "never", "last_success_at": None}, {}
    late = row.last_success_at is None or now - row.last_success_at > longest
    failed = row.last_success_at is None or row.last_cycle_at > row.last_success_at
    state = "ok" if not late and (key == "worker" or not failed) else "failed" if failed else "late"
    return {"state": state, "last_success_at": moment(row.last_success_at)}, row.stats


def file_bytes():
    """The size of all files. Each household is counted in its own scope, as row security demands."""
    total = 0
    for home in Household.objects.values_list("id", flat=True).iterator():
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home)])
            total += sum(FileObject.objects.filter(household_id=home).values_list("size", flat=True))
    return total


def database_bytes():
    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            cursor.execute("SELECT pg_database_size(current_database())")
        else:
            cursor.execute("SELECT page_count * page_size FROM pragma_page_count(), pragma_page_size()")
        return cursor.fetchone()[0]


def telegram():
    if settings.TELEGRAM_MODE == "off":
        return {"state": "off", "mode": "off"}
    recent = TelegramUpdate.objects.filter(received_at__gt=timezone.now() - timedelta(days=1))
    failed = recent.filter(status="failed").count()
    last = TelegramUpdate.objects.order_by("-received_at").values_list("received_at", flat=True).first()
    return {
        "state": "failed" if failed else "ok" if last else "quiet",
        "mode": settings.TELEGRAM_MODE,
        "bot": settings.TELEGRAM_BOT_USERNAME,
        "linked": TelegramAccount.objects.count(),
        "last_message_at": moment(last),
        "failed_today": failed,
    }


def overview():
    with ThreadPoolExecutor(3) as pool:
        checks = [pool.submit(check) for check in (models, speech, scanner)]
        assistant, voice, antivirus = [check.result() for check in checks]
    backup, saved = running("backup", BACKUP_LATE)
    try:
        free = shutil.disk_usage(settings.ATTACHMENT_ROOT).free
    except OSError:
        free = None
    return {
        "version": settings.HOUSEHOLD_VERSION,
        "protocol": "household.v1",
        "households": Household.objects.filter(deleted_at__isnull=True).count(),
        "people": get_user_model().objects.filter(is_active=True).count(),
        "assistant": assistant,
        "speech": voice,
        "storage": {
            "database_bytes": database_bytes(),
            "file_bytes": file_bytes(),
            "free_bytes": free,
            "quota_bytes": quota_bytes(),
            "antivirus": antivirus,
        },
        "worker": running("worker", WORKER_SILENT)[0],
        "backup": {**backup, **{name: saved.get(name) for name in ("bytes", "files", "kept", "offsite")}},
        "telegram": telegram(),
    }


def register_installation_routes(api, db_endpoint):
    @api.get("/api/installation")
    @db_endpoint
    def installation(request: Request):
        if not user_for(request).is_staff:
            fail("forbidden", "Only the person who runs this installation can see this", 403)
        return overview()
