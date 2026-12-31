"""Requests that leave the server: shown first, sent exactly as shown, and kept as a private receipt."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from .crypto import seal, unseal
from .kernel import fail, transaction_actor
from .models import CloudRequest

BOX = "household.cloud.request.v1"
KEEP = timedelta(days=30)
KNOWN = json.loads((Path(__file__).parent / "providers.json").read_text())


class NeedsApproval(Exception):
    """Nothing was sent. The person has to see this text first."""

    def __init__(self, request):
        self.request = request
        super().__init__("This request is waiting for approval")


def policy(host):
    """What the provider says about training and retention, and when somebody last checked."""
    known = KNOWN.get(host)
    return {"host": host, "known": bool(known), **(known or {"name": host})}


def shown(row):
    """The request for its own sender: the same text, split into the parts a person can read."""
    body = unseal(BOX, row.body_encrypted) or ""
    try:
        data = json.loads(body)
    except ValueError:
        data = {}
    parts = [{"role": "instructions", "text": data["instructions"]}] if data.get("instructions") else []
    for item in data.get("messages") or data.get("input") or []:
        parts.append({"role": item["role"], "text": item["content"]})
    return {
        **listed(row),
        "size": len(body.encode()),
        "parts": parts,
        "raw": body,
        "answer": (unseal(BOX, row.answer_encrypted) or "") if row.answer_encrypted else "",
    }


def listed(row):
    return {
        "id": str(row.id),
        "model": row.model,
        "status": row.status,
        "sends": row.sends,
        "policy": policy(row.host),
        "created_at": row.created_at.isoformat(),
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
    }


def ask(actor, turn, host, info, body, send):
    """Send one exact request, unless this turn already has its answer or its sender has not seen it."""
    digest = hashlib.sha256(f"{host}\0{body}".encode()).hexdigest()
    with transaction.atomic():
        _, actor = transaction_actor(actor)
        turn.refresh_from_db()
        row, _ = CloudRequest.objects.get_or_create(
            turn=turn,
            digest=digest,
            defaults={
                "household_id": actor.household_id,
                "member": actor,
                "host": host,
                "model": info["model"],
                "body_encrypted": seal(BOX, body),
            },
        )
        if row.status == "answered":
            answer = unseal(BOX, row.answer_encrypted)
            if answer is not None:
                return answer
        allowed = not actor.ai_preview or row.approved or bool(turn.result.get("_approve_rest"))
        if allowed:
            # Recorded before the network call, so a crash can never hide something that was sent.
            row.status, row.approved, row.sends = "sent", True, row.sends + 1
            row.sent_at = timezone.now()
            row.save(update_fields=["status", "approved", "sends", "sent_at"])
    if not allowed:
        raise NeedsApproval(row)
    try:
        answer = send()
    except Exception:
        record(actor, row, status="failed")
        raise
    record(actor, row, status="answered", answer_encrypted=seal(BOX, answer))
    return answer


@transaction.atomic
def record(actor, row, **fields):
    _, actor = transaction_actor(actor)
    CloudRequest.objects.filter(pk=row.pk, member=actor).update(**fields)


def approve(actor, turn, request_id):
    """Called inside the turn's transaction. Only the sender's own waiting request can be approved."""
    changed = CloudRequest.objects.filter(
        pk=request_id, turn=turn, member=actor, status__in=["waiting", "failed"]
    ).update(approved=True)
    if not changed:
        fail("approval_expired", "This request changed or expired. Send your message again", 409)


@transaction.atomic
def receipts(actor, limit=50):
    _, actor = transaction_actor(actor)
    return [listed(row) for row in sent_by(actor)[:limit]]


def sent_by(actor):
    rows = CloudRequest.objects.filter(household_id=actor.household_id, member=actor, sends__gt=0)
    return rows.order_by("-created_at")


@transaction.atomic
def receipt(actor, request_id):
    _, actor = transaction_actor(actor)
    row = CloudRequest.objects.filter(household_id=actor.household_id, member=actor, pk=request_id).first()
    if row is None:
        fail("not_found", "Receipt not found", 404)
    return shown(row)


@transaction.atomic
def forget_receipts(actor):
    _, actor = transaction_actor(actor)
    CloudRequest.objects.filter(household_id=actor.household_id, member=actor).delete()


def forget_member(home_id, **members):
    """A person left: their sign-in, receipts and prepared changes go with them."""
    from .integrations import set_scope
    from .models import ConnectionCode, HeldDraft, ProviderAccount

    set_scope(home_id)
    ConnectionCode.objects.filter(member__household_id=home_id, **members).delete()
    for model in (HeldDraft, ProviderAccount, CloudRequest):
        model.objects.filter(household_id=home_id, **members).delete()


def purge_requests():
    from .integrations import set_scope
    from .models import ConnectionCode, HeldDraft, Household

    now, removed = timezone.now(), 0
    ConnectionCode.objects.filter(expires_at__lt=now).delete()
    for home_id in Household.objects.order_by("id").values_list("id", flat=True).iterator():
        with transaction.atomic():
            set_scope(home_id)
            HeldDraft.objects.filter(household_id=home_id, expires_at__lt=now).delete()
            old = CloudRequest.objects.filter(household_id=home_id)
            removed += old.filter(created_at__lt=now - KEEP).delete()[0]
            removed += old.filter(status="waiting", created_at__lt=now - timedelta(days=1)).delete()[0]
    return removed
