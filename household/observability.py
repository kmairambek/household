"""Safe structured diagnostics and internal aggregate metrics."""

import ipaddress
import logging
import math
import re
import threading
import traceback
from collections import Counter, defaultdict
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

from django.apps import apps
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone

from config.logging import safe_metadata, safe_uuid

from .ops_models import WorkerHeartbeat

CONTEXT = ContextVar("household_request_context", default=None)
LOGGER = logging.getLogger("household.operations")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 180)
LOCK = threading.Lock()
REQUESTS = Counter()
DURATIONS = defaultdict(lambda: {"sum": 0.0, "buckets": Counter()})
_SENTRY_INITIALIZED = False


def route_label(method, path, routes):
    # Only registered route templates are labels. Never expose raw parameters,
    # query strings, unmatched URLs, or caller-controlled cardinality.
    for route_method, pattern, *_ in routes:
        if method == route_method and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", pattern), path):
            return pattern
    return "/unmatched"


def request_context(request, routes):
    incoming = request.META.get("HTTP_X_REQUEST_ID", "")
    method = str(request.method).upper()
    return {
        "request_id": safe_uuid(incoming) or str(uuid4()),
        "method": method
        if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
        else "OTHER",
        "path": route_label(method, request.path, routes),
        "source": "api",
    }


def bind_actor(actor, source="api"):
    context = CONTEXT.get()
    if context is not None:
        # The context dict is shared with sync ORM segments through asgiref's
        # context copy; each request owns its dict and resets it in finally.
        context.update(household=str(actor.household_id), member=actor.pk, source=source)


def log_event(event, *, level=logging.INFO, **fields):
    LOGGER.log(level, "", extra={"safe_event": event, "safe_fields": {**(CONTEXT.get() or {}), **fields}})


def observe_request(context, status, seconds):
    key = (context["method"], context["path"], status)
    with LOCK:
        REQUESTS[key] += 1
        values = DURATIONS[key]
        values["sum"] += max(0, seconds)
        for bound in BUCKETS:
            if seconds <= bound:
                values["buckets"][bound] += 1
    log_event("request_completed", **context, status=status, duration_ms=seconds * 1000)


def scrub_sentry_event(event, hint=None):
    # Rebuild from a strict allowlist. Dropping the entire request, headers,
    # breadcrumbs, extras and locals also catches nested initData/bearer fields.
    clean = {"platform": "python", "level": "error"}
    event_id = event.get("event_id")
    if isinstance(event_id, str) and re.fullmatch(r"[a-f0-9]{32}", event_id):
        clean["event_id"] = event_id
    stamp = event.get("timestamp")
    if type(stamp) in (int, float) and math.isfinite(stamp):
        clean["timestamp"] = stamp
    elif isinstance(stamp, str) and re.fullmatch(r"[0-9T:.+Z-]{10,40}", stamp):
        clean["timestamp"] = stamp
    tags = safe_metadata(event.get("tags", {}))
    clean["tags"] = {
        key: value for key, value in tags.items() if value is not None and key not in {"household", "member"}
    }
    values = []
    for value in event.get("exception", {}).get("values", [])[:5]:
        kind = value.get("type", "Error")
        if not isinstance(kind, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,79}", kind):
            kind = "Error"
        frames = []
        for frame in value.get("stacktrace", {}).get("frames", [])[-30:]:
            filename = Path(str(frame.get("filename", ""))).name
            function = frame.get("function", "")
            lineno = frame.get("lineno")
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", filename) and type(lineno) is int:
                frames.append(
                    {
                        "filename": filename,
                        "function": function
                        if isinstance(function, str) and re.fullmatch(r"[A-Za-z0-9_.<>]{1,100}", function)
                        else "unknown",
                        "lineno": lineno,
                    }
                )
        values.append(
            {"type": kind, "value": "Unhandled application error", "stacktrace": {"frames": frames}}
        )
    clean["exception"] = {"values": values}
    return clean


def initialize_sentry():
    global _SENTRY_INITIALIZED
    if _SENTRY_INITIALIZED or not getattr(settings, "SENTRY_DSN", ""):
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=getattr(settings, "SENTRY_ENVIRONMENT", "production"),
        release=getattr(settings, "HOUSEHOLD_VERSION", "local"),
        send_default_pii=False,
        default_integrations=False,
        auto_enabling_integrations=False,
        include_local_variables=False,
        include_source_context=False,
        max_request_body_size="never",
        max_breadcrumbs=0,
        auto_session_tracking=False,
        send_client_reports=False,
        enable_logs=False,
        traces_sample_rate=0,
        profiles_sample_rate=0,
        before_send=scrub_sentry_event,
        before_breadcrumb=lambda breadcrumb, hint: None,
    )
    _SENTRY_INITIALIZED = True


def capture_error(error, *, source="api"):
    log_event("unhandled_error", level=logging.ERROR, source=source)
    if not getattr(settings, "SENTRY_DSN", ""):
        return
    try:
        initialize_sentry()
        import sentry_sdk

        frames = [
            {"filename": frame.filename, "function": frame.name, "lineno": frame.lineno}
            for frame in traceback.extract_tb(error.__traceback__)
        ]
        sentry_sdk.capture_event(
            scrub_sentry_event(
                {
                    "exception": {
                        "values": [{"type": type(error).__name__, "stacktrace": {"frames": frames}}]
                    },
                    "tags": {**(CONTEXT.get() or {}), "source": source},
                }
            )
        )
    except Exception:
        log_event("error_tracking_unavailable", level=logging.WARNING, source=source)


def internal_metrics_allowed(request):
    # Check the direct socket peer only. Public forwarding headers cannot make
    # an external request internal; Caddy additionally denies the public path.
    if "HTTP_X_REAL_IP" in request.META or "HTTP_X_FORWARDED_FOR" in request.META:
        # Caddy always supplies these on public proxy requests. A metrics scrape
        # must connect directly, even when router normalization accepts an alias.
        return False
    raw = request.META.get("REMOTE_ADDR") or getattr(request, "client_ip", "")
    try:
        peer = ipaddress.ip_address(str(raw))
        return any(
            peer in ipaddress.ip_network(cidr, strict=False)
            for cidr in getattr(settings, "METRICS_ALLOWED_CIDRS", ["127.0.0.0/8", "::1/128"])
        )
    except ValueError:
        return False


def operational_snapshot():
    """Aggregate tenant tables inside each existing RLS scope, never bypass RLS."""
    from .models import Household

    counts = defaultdict(Counter)
    models = [
        ("webhook", apps.get_model("household", "WebhookDelivery"), "status"),
        ("turn", apps.get_model("household", "AgentTurn"), "status"),
        ("notification", apps.get_model("household", "Notification"), None),
    ]
    for model_name in ("NotificationDelivery", "TelegramDelivery"):
        try:
            models.append(("telegram", apps.get_model("household", model_name), "status"))
            break
        except LookupError:
            pass
    for home_id in Household.objects.values_list("id", flat=True).iterator():
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home_id)])
                    cursor.execute("SET LOCAL statement_timeout = '5000ms'")
            for label, model, field in models:
                rows = model.objects.filter(household_id=home_id)
                if field:
                    for row in rows.values(field).annotate(count=Count("pk")):
                        state = row[field]
                        if state in {
                            "running",
                            "completed",
                            "failed",
                            "pending",
                            "retry",
                            "sending",
                            "delivered",
                            "cancelled",
                        }:
                            counts[label][state] += row["count"]
                else:
                    counts[label]["stored"] += rows.count()
    return dict(counts)


def touch_worker_heartbeat(*, reminders=0, webhooks=0, telegram=0, failed=False, snapshot=False):
    now = timezone.now()
    stats = operational_snapshot() if snapshot else None
    with transaction.atomic():
        row, _ = WorkerHeartbeat.objects.get_or_create(key="worker", defaults={"last_cycle_at": now})
        row = WorkerHeartbeat.objects.select_for_update().get(pk=row.pk)
        row.last_cycle_at = now
        row.cycle_count += 1
        row.failure_count += int(failed)
        if not failed:
            row.last_success_at = now
        row.reminders_created += reminders
        row.webhook_delivered += webhooks
        row.telegram_delivered += telegram
        if stats is not None:
            row.stats, row.stats_at = stats, now
        row.save()
    Path(getattr(settings, "WORKER_HEARTBEAT_PATH", "/tmp/worker-heartbeat")).touch()


def metrics_text():
    lines = [
        "# HELP household_http_requests_total Completed HTTP responses by registered route.",
        "# TYPE household_http_requests_total counter",
        "# HELP household_http_request_duration_seconds Time until response headers, excluding streaming body.",
        "# TYPE household_http_request_duration_seconds histogram",
    ]
    with LOCK:
        for (method, route, status), count in sorted(REQUESTS.items()):
            labels = f'method="{method}",route="{route}",status="{status}"'
            lines.append(f"household_http_requests_total{{{labels}}} {count}")
            values = DURATIONS[(method, route, status)]
            for bound in BUCKETS:
                lines.append(
                    f'household_http_request_duration_seconds_bucket{{{labels},le="{bound}"}} {values["buckets"][bound]}'
                )
            lines.extend(
                [
                    f'household_http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {count}',
                    f"household_http_request_duration_seconds_sum{{{labels}}} {values['sum']}",
                    f"household_http_request_duration_seconds_count{{{labels}}} {count}",
                ]
            )
    row = WorkerHeartbeat.objects.filter(key="worker").first()
    now = timezone.now()
    age = max(0, (now - row.last_cycle_at).total_seconds()) if row else -1
    success_age = max(0, (now - row.last_success_at).total_seconds()) if row and row.last_success_at else -1
    lines.extend(
        [
            "# TYPE household_worker_last_cycle_age_seconds gauge",
            f"household_worker_last_cycle_age_seconds {age}",
            "# TYPE household_worker_last_success_age_seconds gauge",
            f"household_worker_last_success_age_seconds {success_age}",
        ]
    )
    if row:
        lines.extend(
            [
                f"household_worker_cycles_total {row.cycle_count}",
                f"household_worker_failures_total {row.failure_count}",
                f"household_reminders_created_total {row.reminders_created}",
                f"household_webhooks_delivered_total {row.webhook_delivered}",
                f"household_telegram_delivered_total {row.telegram_delivered}",
                f"household_operational_snapshot_age_seconds {max(0, (now - row.stats_at).total_seconds()) if row.stats_at else -1}",
            ]
        )
        for kind, values in row.stats.items():
            for state, count in values.items():
                if (
                    kind in {"webhook", "telegram", "turn", "notification"}
                    and state
                    in {
                        "running",
                        "completed",
                        "failed",
                        "pending",
                        "retry",
                        "sending",
                        "delivered",
                        "cancelled",
                        "stored",
                    }
                    and type(count) is int
                ):
                    metric = (
                        "household_outbox_depth"
                        if kind in {"webhook", "telegram"}
                        else "household_agent_turns"
                        if kind == "turn"
                        else "household_notifications"
                    )
                    lines.append(f'{metric}{{kind="{kind}",status="{state}"}} {count}')
    return "\n".join(lines) + "\n"
