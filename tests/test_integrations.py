import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from django.db import transaction
from django.utils import timezone

from household.integration_models import Webhook, WebhookDelivery
from household.integrations import deliver_webhooks, token_actor, validate_destination, webhook_secret
from household.kernel import KernelError, execute, query_rows, receipt
from household.models import APIToken
from household_sdk.contracts import Query
from tests.sample_space import sample_space
from tests.starter import starter_request


def make_token(owner, scopes=None):
    raw = "hh_" + "test-secret-x" * 3
    token = APIToken.objects.create(
        member=owner,
        label="Test bridge",
        key_hash=hashlib.sha256(raw.encode()).hexdigest(),
        prefix=raw[:11],
        scopes=scopes or ["read", "write"],
        expires_at=timezone.now() + timedelta(days=1),
    )
    return raw, token


def hook_for(owner, settings):
    settings.WEBHOOK_ALLOWED_URLS = ["https://receiver.example/events"]
    return Webhook.objects.create(
        household=owner.household,
        created_by=owner,
        label="Test receiver",
        url=settings.WEBHOOK_ALLOWED_URLS[0],
        events=["changes.committed"],
    )


def test_token_scope_expiry_revocation_and_current_authority(owner):
    raw, token = make_token(owner, ["read"])
    assert token_actor("Bearer " + raw, "read").id == owner.id
    with pytest.raises(KernelError) as exc:
        token_actor("Bearer " + raw, "write")
    assert exc.value.status == 403
    owner.is_active = False
    owner.save()
    with pytest.raises(KernelError):
        token_actor("Bearer " + raw, "read")
    owner.is_active = True
    owner.save()
    token.revoked_at = timezone.now()
    token.save()
    with pytest.raises(KernelError):
        token_actor("Bearer " + raw, "read")
    token.revoked_at = None
    token.expires_at = timezone.now() - timedelta(seconds=1)
    token.save()
    with pytest.raises(KernelError):
        token_actor("Bearer " + raw, "read")


def test_outbox_commit_is_atomic_metadata_only_and_idempotent(owner, settings):
    hook_for(owner, settings)
    request = sample_space(0, "outbox-garage")
    request.summary = "Private summary never sent to integration"
    with pytest.raises(RuntimeError), transaction.atomic():
        execute(owner, request)
        assert WebhookDelivery.objects.count() == 1
        raise RuntimeError("Rollback")
    assert WebhookDelivery.objects.count() == 0
    first = execute(owner, request)
    assert execute(owner, request) == first
    row = WebhookDelivery.objects.get()
    payload = json.dumps(row.payload)
    assert "Private summary" not in payload
    assert "Toyota" not in payload
    assert row.payload["change"]["id"] == first["id"]


def test_signed_delivery_retry_and_recipient_dedup_identifier(owner, settings):
    hook = hook_for(owner, settings)
    execute(owner, sample_space(0, "delivery-garage"))
    received = []

    def receiver(request):
        parts = dict(x.split("=", 1) for x in request.headers["X-Household-Signature"].split(","))
        expected = hmac.new(
            webhook_secret(hook.id).encode(), parts["t"].encode() + b"." + request.content, hashlib.sha256
        ).hexdigest()
        assert hmac.compare_digest(parts["v1"], expected)
        received.append(json.loads(request.content)["delivery_id"])
        return httpx.Response(503 if len(received) == 1 else 204)

    factory = httpx.AsyncClient
    with patch(
        "household.integrations.httpx.AsyncClient",
        side_effect=lambda **kwargs: factory(transport=httpx.MockTransport(receiver), **kwargs),
    ):
        assert deliver_webhooks() == 0
        row = WebhookDelivery.objects.get()
        assert row.status == "retry" and row.attempts == 1
        assert deliver_webhooks() == 0
        row.available_at = timezone.now() - timedelta(seconds=1)
        row.save()
        assert deliver_webhooks() == 1
        assert deliver_webhooks() == 0
    assert received == [str(row.id), str(row.id)]
    row.refresh_from_db()
    assert row.status == "delivered" and row.attempts == 2


def test_disabled_connection_and_lost_owner_access_cancel_delivery(owner, settings):
    hook_for(owner, settings)
    execute(owner, sample_space(0, "cancel-garage"))
    owner.role = "adult"
    owner.save()
    with patch("household.integrations.httpx.AsyncClient") as network:
        assert deliver_webhooks() == 0
        network.assert_not_called()
    assert WebhookDelivery.objects.get().status == "cancelled"


def test_webhook_exact_destination_allowlist_and_no_credentials(settings):
    settings.WEBHOOK_ALLOWED_URLS = ["https://example.com/events"]
    assert validate_destination("https://example.com/events")
    for url in [
        "https://example.com/events?next=http://localhost",
        "http://169.254.169.254/",
        "https://evil.example/events",
    ]:
        with pytest.raises(KernelError):
            validate_destination(url)
    settings.WEBHOOK_ALLOWED_URLS = ["https://user:secret@example.com/events"]
    with pytest.raises(KernelError):
        validate_destination(settings.WEBHOOK_ALLOWED_URLS[0])


def test_household_starter_is_valid_real_data(owner):
    result = execute(owner, starter_request())
    assert result["operation_count"] == 15


def test_query_serialization_has_constant_database_queries(owner, django_assert_num_queries):
    execute(owner, starter_request())
    from household.models import Resource

    for i in range(100):
        Resource.objects.create(
            household=owner.household,
            owner=owner,
            kind="record",
            key=f"extra_{i}",
            body={"type_key": "grocery", "visibility": "household", "data": {"title": f"Item {i}"}},
        )
    # The collection, the totals, which entries, and those entries: the same four for any number of them.
    with django_assert_num_queries(4):
        result = query_rows(owner, Query(type_key="grocery", limit=200))
    assert result["total"] == 102


def test_history_summary_does_not_survive_authority_change(owner):
    from household.models import ChangeSet

    execute(owner, starter_request())
    change = ChangeSet.objects.select_related("actor").get()
    assert receipt(change)["summary"].startswith("Created shared")
    owner.role = "member"
    owner.save()
    change = ChangeSet.objects.select_related("actor").get()
    assert "Created shared" not in receipt(change)["summary"]


def test_webhook_cancellations_obey_global_batch_limit(owner, settings):
    hook = hook_for(owner, settings)
    for i in range(4):
        WebhookDelivery.objects.create(
            household=owner.household, webhook=hook, event_key=f"cancel-{i}", event="connection.test"
        )
    hook.enabled = False
    hook.save()
    assert deliver_webhooks(limit=2) == 0
    assert WebhookDelivery.objects.filter(status="cancelled").count() == 2
    assert WebhookDelivery.objects.filter(status="pending").count() == 2


def test_webhook_queue_rotates_between_busy_households(owner, another_home, settings):
    import household.integrations as integrations

    integrations._webhook_cursor = None
    for actor in [owner, another_home]:
        hook = hook_for(actor, settings)
        for i in range(3):
            WebhookDelivery.objects.create(
                household=actor.household, webhook=hook, event_key=f"fair-{i}", event="connection.test"
            )
    with patch("household.integrations.send_delivery", return_value=204):
        assert deliver_webhooks(limit=1) == 1
        assert deliver_webhooks(limit=1) == 1
    assert WebhookDelivery.objects.filter(status="delivered", household=owner.household).count() == 1
    assert WebhookDelivery.objects.filter(status="delivered", household=another_home.household).count() == 1


@pytest.mark.parametrize("revocation", ["household", "hook", "owner"])
def test_revocation_after_claim_prevents_webhook_dispatch(owner, settings, revocation):
    from household.integrations import dispatch_webhook

    hook = hook_for(owner, settings)
    execute(owner, sample_space(0, "revocation-after-claim"))

    def revoke_then_dispatch(row, runner):
        if revocation == "household":
            owner.household.deleted_at = timezone.now()
            owner.household.save(update_fields=["deleted_at"])
        elif revocation == "hook":
            hook.enabled = False
            hook.save(update_fields=["enabled"])
        else:
            owner.is_active = False
            owner.save(update_fields=["is_active"])
        return dispatch_webhook(row, runner)

    with (
        patch("household.integrations.dispatch_webhook", side_effect=revoke_then_dispatch),
        patch("household.integrations.send_delivery") as send,
    ):
        assert deliver_webhooks() == 0
    send.assert_not_called()
    assert WebhookDelivery.objects.get().status == "cancelled"
