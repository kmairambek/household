"""Session-authenticated provider controls and actor-scoped assistant history."""

import asyncio
import re
import time
from typing import Literal

from django.contrib.auth import get_user
from django.db import transaction
from django_bolt import Request
from django_bolt.middleware import rate_limit
from django_bolt.responses import EventSourceResponse
from pydantic import Field

from household_sdk.contracts import Contract

from .agent import probe_provider, provider_catalog, provider_info, turn_history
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
