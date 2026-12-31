"""Scoped inbound capabilities and bounded, signed outbound notifications."""

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import timedelta
from itertools import chain
from urllib.parse import urlparse
from uuid import UUID, uuid4

import httpx
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django_bolt import Request
from django_bolt.middleware import rate_limit
from pydantic import Field

from household_sdk.contracts import ChangeRequest, Contract, ReadQuery, UndoRequest

from .integration_models import Webhook, WebhookDelivery
from .kernel import describe, execute, fail, query_rows, transaction_actor, undo
from .models import APIToken, Household, Member
from .observability import log_event


def token_actor(raw, scope):
    return token_access(raw, scope)[0]


@transaction.atomic
def token_access(raw, scope, door="api"):
    """Who this token speaks for. An assistant that signed in may only use the door made for it."""
    if not raw.startswith("Bearer hh_") or len(raw) > 200:
        fail("invalid_token", "A valid integration token is required", 401)
    key_hash = hashlib.sha256(raw[7:].encode()).hexdigest()
    token = (
        APIToken.objects.select_related("member__user", "member__household")
        .filter(key_hash=key_hash, revoked_at__isnull=True, expires_at__gt=timezone.now())
        .first()
    )
    if not token or not token.member.is_active or not token.member.user.is_active:
        fail("invalid_token", "A valid integration token is required", 401)
    # Account revocation takes the household lock first. Use the same order and
    # re-read the capability after waiting; an earlier token lookup is no grant.
    _, actor = transaction_actor(token.member)
    token = APIToken.objects.filter(
        pk=token.pk, member=actor, revoked_at__isnull=True, expires_at__gt=timezone.now()
    ).first()
    if token is None:
        fail("invalid_token", "A valid integration token is required", 401)
    if token.client_name and door != "mcp":
        fail("invalid_token", "A valid integration token is required", 401)
    if door == "mcp" and not actor.household.outside_assistants:
        fail("assistants_off", "The household owner has not allowed outside assistants", 403)
    if scope not in token.scopes:
        fail("insufficient_scope", "This token does not grant that capability", 403)
    APIToken.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
    return actor, token


def validate_destination(url):
    parsed = urlparse(url)
    if url not in settings.WEBHOOK_ALLOWED_URLS:
        fail("destination_not_allowed", "The installation operator must allow this exact webhook URL", 422)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        fail("invalid_destination", "Webhook URLs cannot contain credentials, queries, or fragments", 422)
    if parsed.scheme != "https" and not (
        settings.DEBUG and parsed.scheme == "http" and parsed.hostname == "webhook-receiver"
    ):
        fail("invalid_destination", "Webhooks require HTTPS outside the bundled local test receiver", 422)
    return url


def webhook_secret(hook_id):
    # Per-hook secrets need not be stored in plaintext. Installation key rotation
    # rotates these too; receivers must be updated using newly created hooks.
    return (
        "whsec_"
        + hmac.new(
            settings.SECRET_KEY.encode(), f"household-webhook-v1:{hook_id}".encode(), hashlib.sha256
        ).hexdigest()
    )


def hook_json(hook):
    return {
        "id": str(hook.id),
        "label": hook.label,
        "url": hook.url,
        "events": hook.events,
        "enabled": hook.enabled,
        "created_at": hook.created_at.isoformat(),
    }


def delivery_json(row):
    return {
        "id": str(row.id),
        "event": row.event,
        "status": row.status,
        "attempts": row.attempts,
        "response_status": row.response_status,
        "created_at": row.created_at.isoformat(),
        "last_error": row.last_error,
    }


def owner_for(request):
    from .api import actor_for

    _, actor = transaction_actor(actor_for(request))
    if actor.role != "owner":
        fail("forbidden", "Only a household owner can manage outbound connections", 403)
    return actor


class HookInput(Contract):
    label: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=500)
    events: list[str] = Field(default_factory=lambda: ["changes.committed"], min_length=1, max_length=1)


class HookToggle(Contract):
    enabled: bool


def register_integration_routes(api, db_endpoint):
    @api.get("/api/household/webhooks")
    @db_endpoint
    @transaction.atomic
    def list_hooks(request: Request):
        actor = owner_for(request)
        return {
            "items": [hook_json(h) for h in Webhook.objects.filter(household_id=actor.household_id)],
            "allowed_urls": settings.WEBHOOK_ALLOWED_URLS,
        }

    @api.post("/api/household/webhooks")
    @db_endpoint
    @transaction.atomic
    def create_hook(request: Request):
        actor = owner_for(request)
        data = HookInput.model_validate_json(request.body)
        if data.events != ["changes.committed"]:
            fail("invalid_event", "Supported event: changes.committed", 422)
        validate_destination(data.url)
        if Webhook.objects.filter(household_id=actor.household_id).count() >= 10:
            fail("limit_reached", "This household already has ten connections", 422)
        hook = Webhook.objects.create(household_id=actor.household_id, created_by=actor, **data.model_dump())
        return {**hook_json(hook), "secret": webhook_secret(hook.id)}

    @api.post("/api/household/webhooks/{hook_id}/toggle")
    @db_endpoint
    @transaction.atomic
    def toggle_hook(request: Request, hook_id: UUID):
        actor = owner_for(request)
        data = HookToggle.model_validate_json(request.body)
        hook = Webhook.objects.filter(id=hook_id, household_id=actor.household_id).first()
        if not hook:
            fail("not_found", "Connection not found", 404)
        if data.enabled:
            validate_destination(hook.url)
            # Re-enabling after an owner change explicitly transfers authority.
            hook.created_by = actor
        hook.enabled = data.enabled
        hook.save(update_fields=["enabled", "created_by"])
        return hook_json(hook)

    @api.post("/api/household/webhooks/{hook_id}/test")
    @rate_limit(rps=0.1, burst=2)
    @db_endpoint
    @transaction.atomic
    def ping_hook(request: Request, hook_id: UUID):
        actor = owner_for(request)
        hook = Webhook.objects.filter(id=hook_id, household_id=actor.household_id, enabled=True).first()
        if not hook:
            fail("not_found", "Enabled connection not found", 404)
        validate_destination(hook.url)
        row = WebhookDelivery.objects.create(
            household_id=actor.household_id,
            webhook=hook,
            event_key="ping:" + str(uuid4()),
            event="connection.test",
            payload={
                "protocol": "household.v1",
                "event": "connection.test",
                "household_id": str(actor.household_id),
            },
        )
        return delivery_json(row)

    @api.get("/api/household/webhooks/{hook_id}/deliveries")
    @db_endpoint
    @transaction.atomic
    def deliveries(request: Request, hook_id: UUID):
        actor = owner_for(request)
        if not Webhook.objects.filter(id=hook_id, household_id=actor.household_id).exists():
            fail("not_found", "Connection not found", 404)
        return {
            "items": [
                delivery_json(row)
                for row in WebhookDelivery.objects.filter(
                    household_id=actor.household_id, webhook_id=hook_id
                ).order_by("-created_at")[:30]
            ]
        }

    # These routes accept ONLY explicit bearer capabilities, never browser cookies.
    # CSRF remains enabled on all browser/account routes.
    @api.get("/api/integration/v1/state")
    @rate_limit(rps=5, burst=15)
    @db_endpoint
    def integration_state(request: Request):
        with transaction.atomic():
            actor = token_actor(request.headers.get("authorization", ""), "read")
            return describe(actor)

    @api.get("/api/integration/v1/schema")
    @db_endpoint
    @transaction.atomic
    def integration_schema(request: Request):
        token_actor(request.headers.get("authorization", ""), "read")
        return ChangeRequest.model_json_schema()

    @api.post("/api/integration/v1/query")
    @csrf_exempt
    @rate_limit(rps=5, burst=15)
    @db_endpoint
    @transaction.atomic
    def integration_query(request: Request):
        actor = token_actor(request.headers.get("authorization", ""), "read")
        _, actor = transaction_actor(actor)
        return query_rows(actor, ReadQuery.model_validate_json(request.body))

    @api.post("/api/integration/v1/changes")
    @csrf_exempt
    @rate_limit(rps=3, burst=10)
    @db_endpoint
    @transaction.atomic
    def integration_apply(request: Request):
        actor = token_actor(request.headers.get("authorization", ""), "write")
        return execute(actor, ChangeRequest.model_validate_json(request.body), source="integration")

    @api.post("/api/integration/v1/changes/{change_id}/undo")
    @csrf_exempt
    @rate_limit(rps=3, burst=10)
    @db_endpoint
    @transaction.atomic
    def integration_undo(request: Request, change_id: UUID):
        actor = token_actor(request.headers.get("authorization", ""), "write")
        return undo(actor, change_id, UndoRequest.model_validate_json(request.body))


def set_scope(home_id):
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home_id)])


async def send_delivery(url, body, headers):
    # A total wall-clock deadline also bounds peers that slowly trickle headers.
    async with asyncio.timeout(12):
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            async with client.stream("POST", url, content=body, headers=headers) as response:
                return response.status_code


_webhook_cursor = None


def deliver_webhooks(limit=50):
    # Reuse one event loop for the batch while retaining the hard per-request
    # wall-clock deadline that a synchronous socket timeout alone cannot enforce.
    with asyncio.Runner() as runner:
        return _deliver_webhooks(limit, runner)


def _deliver_webhooks(limit, runner):
    """At-least-once delivery with leases, backoff, and stable delivery identifiers."""
    global _webhook_cursor
    sent, attempted = 0, 0
    homes = Household.objects.filter(deleted_at__isnull=True).order_by("id").values_list("id", flat=True)
    home_ids = (
        homes.iterator()
        if _webhook_cursor is None
        else chain(
            homes.filter(id__gt=_webhook_cursor).iterator(), homes.filter(id__lte=_webhook_cursor).iterator()
        )
    )
    for home_id in home_ids:
        _webhook_cursor = home_id
        home_attempts = 0
        while attempted < limit and home_attempts < 5:
            with transaction.atomic():
                home = Household.objects.select_for_update().get(pk=home_id)
                if home.deleted_at is not None:
                    break
                set_scope(home_id)
                row = (
                    WebhookDelivery.objects.select_for_update(skip_locked=connection.vendor == "postgresql")
                    .filter(
                        household_id=home_id,
                        available_at__lte=timezone.now(),
                    )
                    .filter(Q(status__in=["pending", "retry"]) | Q(status="sending"))
                    .order_by("created_at")
                    .first()
                )
                if row is None:
                    break
                home_attempts += 1
                hook = Webhook.objects.get(pk=row.webhook_id, household_id=home_id)
                permitted = Member.objects.filter(
                    id=hook.created_by_id,
                    household_id=home_id,
                    role="owner",
                    is_active=True,
                    user__is_active=True,
                ).exists()
                if not hook.enabled or not permitted:
                    row.status, row.last_error = "cancelled", "Connection disabled or owner access changed"
                    row.save()
                    attempted += 1
                    continue
                row.status, row.attempts = "sending", row.attempts + 1
                row.available_at = timezone.now() + timedelta(minutes=2)
                row.save()
            attempted += 1
            status, error, response_status = "delivered", "", None
            try:
                response_status = dispatch_webhook(row, runner)
                if response_status is None:
                    status, error = "cancelled", "Connection disabled or owner access changed"
                elif not 200 <= response_status < 300:
                    raise ValueError("Recipient rejected delivery")
            except Exception:
                status = "failed" if row.attempts >= 6 else "retry"
                error = "Delivery failed; inspect recipient connectivity and signature configuration"
                log_event(
                    "delivery_failed",
                    level=logging.WARNING,
                    source="webhook",
                    household=str(home_id),
                    status=response_status,
                )
            with transaction.atomic():
                set_scope(home_id)
                WebhookDelivery.objects.filter(
                    pk=row.pk, household_id=home_id, status="sending", attempts=row.attempts
                ).update(
                    status=status,
                    last_error=error,
                    response_status=response_status,
                    available_at=timezone.now() + timedelta(seconds=min(3600, 10 * 2**row.attempts)),
                    updated_at=timezone.now(),
                )
            if status == "delivered":
                sent += 1
        if attempted >= limit:
            break
    return sent


def dispatch_webhook(row, runner):
    """Reauthorize a leased event under the same lock as deletion through dispatch."""
    with transaction.atomic():
        home = Household.objects.select_for_update().filter(pk=row.household_id).first()
        if home is None or home.deleted_at is not None:
            return None
        set_scope(home.pk)
        hook = Webhook.objects.filter(
            pk=row.webhook_id,
            household=home,
            enabled=True,
            created_by__role="owner",
            created_by__is_active=True,
            created_by__user__is_active=True,
        ).first()
        if hook is None:
            return None
        validate_destination(hook.url)
        payload = {**row.payload, "delivery_id": str(row.id)}
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(
            webhook_secret(hook.id).encode(), timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
        return runner.run(
            send_delivery(
                hook.url,
                body,
                {
                    "Content-Type": "application/json",
                    "User-Agent": "Household-Webhooks/1",
                    "X-Household-Delivery": str(row.id),
                    "X-Household-Signature": f"t={timestamp},v1={signature}",
                },
            )
        )
