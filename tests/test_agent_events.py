"""Streaming progress uses live session authority and never transmits model data."""

import json
import os
from unittest.mock import patch

import httpx
import pytest
from test_http import create, post
from test_http import server as app_server


@pytest.fixture(scope="module")
def server(request, tmp_path_factory):
    with patch.dict(
        os.environ, {"AI_PROVIDER": "mock", "AI_MODEL": "simulator-v1", "HOUSEHOLD_ALLOW_SIMULATOR": "true"}
    ):
        yield from app_server.__wrapped__(request, tmp_path_factory)


def next_event(lines):
    for line in lines:
        if line.startswith("data: "):
            return json.loads(line[6:])
    pytest.fail("Progress stream ended without an event")


def test_sse_completed_turn_is_scoped_and_contains_only_stage(server):
    with httpx.Client(base_url=server, timeout=10) as client:
        assert client.get("/api/agent/events?key=absent-turn-key").status_code == 401
        create(client, "eventowner")
        result = post(
            client,
            "/api/agent/turn",
            {"message": "Create a reading list", "idempotency_key": "events-completed-turn"},
        )
        assert result.status_code == 200, result.text
        with client.stream("GET", "/api/agent/events?key=events-completed-turn") as response:
            assert response.status_code == 200, response.read()
            assert response.headers["content-type"].startswith("text/event-stream")
            event = next_event(response.iter_lines())
            assert event["stage"] == "completed"
            assert set(event) == {"key", "stage", "revision"}
            assert event["revision"] >= 2
        with httpx.Client(base_url=server, timeout=10) as other:
            create(other, "eventother")
            with other.stream("GET", "/api/agent/events?key=events-completed-turn") as response:
                assert next_event(response.iter_lines())["stage"] == "waiting"


def test_sse_closes_after_live_session_logout(server):
    with httpx.Client(base_url=server, timeout=10) as client:
        create(client, "eventlogout")
        with client.stream("GET", "/api/agent/events?key=events-waiting-turn") as response:
            assert response.status_code == 200, response.read()
            lines = response.iter_lines()
            assert next_event(lines)["stage"] == "waiting"
            assert post(client, "/api/auth/logout", {}).status_code == 200
            event = next_event(lines)
            assert event["stage"] == "failed" and event["code"] == "access_changed"


def test_sse_rejects_stale_household_and_invalid_key(server):
    with httpx.Client(base_url=server, timeout=10) as client:
        create(client, "eventstale")
        result = client.get("/api/agent/events?key=events-stale-turn", headers={"X-Household-ID": "wrong"})
        assert result.status_code == 409
        assert client.get("/api/agent/events?key=bad").status_code == 422


def test_progress_rechecks_member_role_and_hides_another_members_key(owner):
    from types import SimpleNamespace

    from django.contrib.auth import get_user_model
    from django.test import Client

    from household.agent_api import turn_event
    from household.kernel import KernelError
    from household.models import AgentTurn, Member

    client = Client()
    client.force_login(owner.user)
    session = client.session
    session["active_household_id"] = str(owner.household_id)
    session.save()
    request = SimpleNamespace(
        session=session, user=owner.user, META={"HTTP_X_HOUSEHOLD_ID": str(owner.household_id)}
    )
    identity = (owner.pk, owner.household_id, owner.role)
    other = Member.objects.create(
        household=owner.household, user=get_user_model().objects.create_user("samehouseother"), role="adult"
    )
    AgentTurn.objects.create(
        household=owner.household,
        actor=other,
        key="another-members-key",
        request_hash="a" * 64,
        stage="completed",
        status="completed",
        result={"_permission_role": "adult", "message": "Private summary"},
    )
    assert turn_event(request, identity, "another-members-key")["stage"] == "waiting"
    AgentTurn.objects.create(
        household=owner.household,
        actor=owner,
        key="own-legacy-turn-key",
        request_hash="b" * 64,
        status="completed",
        result={"_permission_role": "owner"},
    )
    assert turn_event(request, identity, "own-legacy-turn-key")["stage"] == "completed"
    Member.objects.filter(pk=owner.pk).update(role="viewer")
    with pytest.raises(KernelError) as error:
        turn_event(request, identity, "own-legacy-turn-key")
    assert error.value.code == "access_changed"
