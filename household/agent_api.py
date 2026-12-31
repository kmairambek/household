"""Session-authenticated provider controls and actor-scoped assistant history."""

import asyncio
import re
import time
from typing import Literal
from uuid import UUID

from django.contrib.auth import get_user
from django.db import transaction
from django_bolt import Request
from django_bolt.middleware import rate_limit
from django_bolt.responses import EventSourceResponse, PlainText
from pydantic import Field

from household_sdk.contracts import Contract

from . import cloud, own_account
from .agent import allowed_modes, probe_provider, provider_catalog, provider_info, turn_history
from .db import run_db
from .kernel import KernelError, fail, transaction_actor
from .models import AgentTurn


def refresh_request_session(request):
    session = getattr(request, "session", None)
    if session is not None and session.session_key:
        # Reload server session state so a switch, logout or revocation during
        # a long request cannot continue using its original cached authority.
        if hasattr(session, "_session_cache"):
            del session._session_cache


@transaction.atomic
def turn_event(request, identity, key):
    from .api import actor_for

    refresh_request_session(request)
    request.user = get_user(request)
    _, actor = transaction_actor(actor_for(request))
    if (actor.pk, actor.household_id, actor.role) != identity:
        fail("access_changed", "Household access changed", 409)
    turn = AgentTurn.objects.filter(household_id=actor.household_id, actor=actor, key=key).first()
    if turn is None:
        return {"key": key, "stage": "waiting", "revision": -1}
    if turn.result.get("_permission_role") != actor.role:
        fail("access_changed", "Household access changed", 409)
    return {
        "key": key,
        "stage": turn.status if turn.status in ("completed", "failed") else turn.stage,
        "revision": turn.event_revision,
    }


async def turn_events(request, identity, key):
    previous, deadline = None, time.monotonic() + 240
    while time.monotonic() < deadline:
        try:
            event = await run_db(turn_event, request, identity, key)
        except KernelError:
            yield {"key": key, "stage": "failed", "code": "access_changed"}
            return
        if event != previous:
            yield event
            previous = event
        if event["stage"] in ("completed", "failed"):
            return
        await asyncio.sleep(0.5)


class ProbeInput(Contract):
    provider: Literal["inherit", "disabled", "local", "cloud", "mock"] | None = None
    model: str | None = Field(default=None, max_length=120)


class PrivacyInput(Contract):
    mode: Literal["", "off", "local", "cloud", "account"]
    preview: bool = True


class AddressInput(Contract):
    address: str = Field(min_length=1, max_length=6000)


class ModelInput(Contract):
    model: str = Field(min_length=1, max_length=120)


@transaction.atomic
def set_privacy(actor, data):
    """A person's own choice, inside what the owner allows."""
    home, actor = transaction_actor(actor)
    if data.mode not in ("", "off", *allowed_modes(home)):
        fail("mode_not_allowed", "The household owner has not allowed this", 403)
    if data.mode == "account" and not own_account.connected(actor):
        fail("account_expired", "Connect your account first", 409)
    actor.ai_mode, actor.ai_preview = data.mode, data.preview
    actor.save(update_fields=["ai_mode", "ai_preview"])
    return provider_info(actor)


def loopback_port(request):
    """The port this server answers on, when the person sits at the computer that runs it."""
    name, _, port = request.META.get("HTTP_HOST", "").rpartition(":")
    return int(port) if name in ("localhost", "127.0.0.1") and port.isdigit() else 8088


def register_agent_routes(api, db_endpoint):
    # Imported after the main API's authentication helpers have been defined.
    from .api import actor_for

    @api.get("/api/agent/providers")
    @db_endpoint
    def providers(request: Request):
        actor = actor_for(request)
        return {"providers": provider_catalog(), "selected": provider_info(actor)}

    @api.post("/api/agent/probe")
    @rate_limit(rps=0.1, burst=3)
    @db_endpoint
    def probe(request: Request):
        data = ProbeInput.model_validate_json(request.body)
        return probe_provider(actor_for(request), data.provider, data.model)

    @api.get("/api/agent/history")
    @db_endpoint
    def history(request: Request):
        return {"items": turn_history(actor_for(request))}

    @api.post("/api/agent/privacy")
    @db_endpoint
    def privacy(request: Request):
        return set_privacy(actor_for(request), PrivacyInput.model_validate_json(request.body))

    @api.get("/api/agent/receipts")
    @db_endpoint
    def receipts(request: Request):
        return {"items": cloud.receipts(actor_for(request))}

    @api.get("/api/agent/receipts/{request_id}")
    @db_endpoint
    def receipt(request: Request, request_id: UUID):
        return cloud.receipt(actor_for(request), request_id)

    @api.post("/api/agent/receipts/forget")
    @db_endpoint
    def forget(request: Request):
        cloud.forget_receipts(actor_for(request))
        return {"ok": True}

    @api.get("/api/agent/account")
    @db_endpoint
    def account(request: Request):
        return own_account.snapshot(actor_for(request))

    @api.post("/api/agent/account/start")
    @rate_limit(rps=0.2, burst=5)
    @db_endpoint
    def account_start(request: Request):
        return own_account.start(actor_for(request), loopback_port(request))

    @api.get("/api/agent/account/callback")
    @rate_limit(rps=0.2, burst=5)
    @db_endpoint
    def account_callback(request: Request):
        # Arrives on 127.0.0.1 without a session. The signed state says whose sign-in this is.
        from .telegram_messages import message

        own_account.finish(dict(request.query))
        return PlainText(message("account_connected"))

    @api.post("/api/agent/account/finish")
    @rate_limit(rps=0.2, burst=5)
    @db_endpoint
    def account_finish(request: Request):
        return own_account.finish_address(
            actor_for(request), AddressInput.model_validate_json(request.body).address
        )

    @api.post("/api/agent/account/model")
    @db_endpoint
    def account_model(request: Request):
        actor = actor_for(request)
        own_account.choose_model(actor, ModelInput.model_validate_json(request.body).model)
        return own_account.snapshot(actor)

    @api.post("/api/agent/account/disconnect")
    @db_endpoint
    def account_disconnect(request: Request):
        actor = actor_for(request)
        own_account.disconnect(actor)
        return own_account.snapshot(actor)

    @api.get("/api/agent/events")
    @rate_limit(rps=0.2, burst=8)
    async def events(request: Request, key: str):
        if not re.fullmatch(r"[A-Za-z0-9_:\-]{8,120}", key):
            fail("invalid_key", "Choose a valid assistant request key", 422)
        actor = await run_db(actor_for, request)
        identity = (actor.pk, actor.household_id, actor.role)
        await run_db(turn_event, request, identity, key)
        return EventSourceResponse(
            turn_events(request, identity, key),
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
