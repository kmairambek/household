"""An outside assistant signs in and works over real HTTP, as Claude and ChatGPT do."""

import base64
import hashlib
import json
import secrets
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from test_http import create, post, server  # noqa: F401

CALLBACK = "https://assistant.example/callback"


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(
        b"="
    ).decode()


def allow_assistants(browser, allowed=True):
    current = browser.get("/api/household/settings").json()
    saved = post(browser, "/api/household/settings", {**current, "outside_assistants": allowed})
    assert saved.status_code == 200, saved.text


def register(outside, redirect=CALLBACK):
    answer = outside.post(
        "/api/connect/register", json={"client_name": "Example Assistant", "redirect_uris": [redirect]}
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["client_id"]


def question(client_id, challenge, server, redirect=CALLBACK, **extra):  # noqa: F811
    return {
        "client_id": client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "read write",
        "state": "opaque-state",
        "resource": server + "/mcp",
        **extra,
    }


def sign_in(browser, outside, server, changes=True):  # noqa: F811
    client_id = register(outside)
    verifier, challenge = pkce()
    answered = post(
        browser,
        "/api/connect/answer",
        {**question(client_id, challenge, server), "allow": True, "allow_changes": changes},
    )
    assert answered.status_code == 200, answered.text
    back = parse_qs(urlparse(answered.json()["redirect"]).query)
    assert back["state"] == ["opaque-state"] and back["iss"] == [server]
    form = {
        "grant_type": "authorization_code",
        "code": back["code"][0],
        "client_id": client_id,
        "code_verifier": verifier,
        "redirect_uri": CALLBACK,
        "resource": server + "/mcp",
    }
    return client_id, form


def exchange(outside, form):
    return outside.post("/api/connect/token", data=form)


def rpc(outside, token, method, params=None, **headers):
    return outside.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}},
        headers={"Authorization": "Bearer " + token, "Accept": "application/json", **headers},
    )


def call(outside, token, name, arguments=None):
    answer = rpc(outside, token, "tools/call", {"name": name, "arguments": arguments or {}})
    assert answer.status_code == 200, answer.text
    result = answer.json()["result"]
    text = result["content"][0]["text"]
    return text if result["isError"] else json.loads(text)


@pytest.fixture
def pair(server):  # noqa: F811
    with httpx.Client(base_url=server) as browser, httpx.Client(base_url=server) as outside:
        create(browser, "mcp-" + secrets.token_hex(4))
        allow_assistants(browser)
        yield browser, outside


def test_an_assistant_finds_its_own_way_in(pair, server):  # noqa: F811
    browser, outside = pair
    refused = outside.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    assert challenge.startswith("Bearer ") and 'scope="read write"' in challenge
    address = challenge.split('resource_metadata="')[1].split('"')[0]
    resource = outside.get(address).json()
    assert resource["resource"] == server + "/mcp"
    issuer = resource["authorization_servers"][0]
    about = outside.get(issuer + "/.well-known/oauth-authorization-server").json()
    assert about["issuer"] == issuer and about["code_challenge_methods_supported"] == ["S256"]
    assert about["authorization_endpoint"] == server + "/connect"

    client_id, form = sign_in(browser, outside, server)
    tokens = exchange(outside, form).json()
    assert tokens["token_type"] == "Bearer" and tokens["scope"] == "read write"
    names = [t["name"] for t in rpc(outside, tokens["access_token"], "tools/list").json()["result"]["tools"]]
    assert names == [
        "describe_household",
        "find_entries",
        "propose_change",
        "apply_change",
        "undo_change",
    ]
    # Its access opens only the door it was made for.
    bearer = {"Authorization": "Bearer " + tokens["access_token"]}
    assert outside.get("/api/integration/v1/state", headers=bearer).status_code == 401
    assert outside.get("/api/state", headers=bearer).status_code == 401
    listed = browser.get("/api/household/tokens").json()["items"][0]
    assert listed["label"] == "Example Assistant" and listed["assistant"]
    assert post(browser, f"/api/household/tokens/{listed['id']}/revoke", {}).status_code == 200
    assert rpc(outside, tokens["access_token"], "tools/list").status_code == 401
    form = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client_id}
    assert exchange(outside, form).json()["error"] == "invalid_grant"


def test_propose_saves_nothing_then_apply_and_undo(pair, server):  # noqa: F811
    browser, outside = pair
    token = exchange(outside, sign_in(browser, outside, server)[1]).json()["access_token"]
    operations = [
        {
            "op": "schema.put_type",
            "key": "walk",
            "definition": {
                "label": "Walk",
                "plural": "Walks",
                "title_field": "name",
                "fields": [{"key": "name", "label": "Name", "kind": "text", "required": True}],
            },
        },
        {"op": "records.create", "key": "walk_one", "type_key": "walk", "data": {"name": "Lake"}},
    ]
    proposal = call(outside, token, "propose_change", {"summary": "Keep walks", "operations": operations})
    assert proposal["saved"] is False
    assert [item["action"] for item in proposal["would_change"]] == ["add", "add"]
    assert browser.get("/api/state").json()["household"]["version"] == 0
    applied = call(outside, token, "apply_change", {"proposal_id": proposal["proposal_id"]})
    assert applied["version"] == 1 and applied["source"] == "mcp"
    assert call(outside, token, "apply_change", {"proposal_id": proposal["proposal_id"]}) == applied
    found = call(outside, token, "find_entries", {"type_key": "walk"})
    assert found["rows"][0]["body"]["data"] == {"name": "Lake"}
    assert call(outside, token, "describe_household")["recent_changes"][0]["id"] == applied["id"]
    undone = call(outside, token, "undo_change", {"change_id": applied["id"]})
    assert undone["undo_of"] == applied["id"]
    # The answer got lost and the assistant asks again.
    assert call(outside, token, "undo_change", {"change_id": applied["id"]}) == undone
    # Brought back by the undo of the undo, the change can be undone once more.
    call(outside, token, "undo_change", {"change_id": undone["id"]})
    assert call(outside, token, "undo_change", {"change_id": applied["id"]})["version"] == 4
    assert "invalid_query" in call(outside, token, "find_entries", {"type_key": "walk"}) or "not_found" in (
        call(outside, token, "find_entries", {"type_key": "walk"})
    )
    wrong = call(outside, token, "propose_change", {"summary": "x", "operations": [{"op": "nothing"}]})
    assert wrong.startswith("Nothing was saved.")


def test_a_reading_connection_cannot_change_anything(pair, server):  # noqa: F811
    browser, outside = pair
    tokens = exchange(outside, sign_in(browser, outside, server, changes=False)[1]).json()
    assert tokens["scope"] == "read"
    tools = rpc(outside, tokens["access_token"], "tools/list").json()["result"]["tools"]
    assert {t["name"] for t in tools} == {"describe_household", "find_entries"}
    refused = rpc(outside, tokens["access_token"], "tools/call", {"name": "apply_change", "arguments": {}})
    assert refused.status_code == 403 and "insufficient_scope" in refused.headers["www-authenticate"]


def test_codes_and_renewal_tokens_work_once(pair, server):  # noqa: F811
    browser, outside = pair
    client_id, form = sign_in(browser, outside, server)
    assert exchange(outside, {**form, "code_verifier": "x" * 60}).json()["error"] == "invalid_grant"
    assert exchange(outside, {**form, "client_id": register(outside)}).json()["error"] == "invalid_grant"
    first = exchange(outside, form).json()
    renewal = {"grant_type": "refresh_token", "client_id": client_id}
    second = exchange(outside, {**renewal, "refresh_token": first["refresh_token"]}).json()
    assert rpc(outside, first["access_token"], "tools/list").status_code == 401
    assert rpc(outside, second["access_token"], "tools/list").status_code == 200
    # A lost reply can be asked for again shortly after; an older token closes the connection.
    third = exchange(outside, {**renewal, "refresh_token": first["refresh_token"]}).json()
    assert rpc(outside, third["access_token"], "tools/list").status_code == 200
    # The same code twice means that somebody else has it.
    assert exchange(outside, form).json()["error"] == "invalid_grant"
    assert rpc(outside, third["access_token"], "tools/list").status_code == 401


def test_the_person_decides_and_only_known_addresses_receive_the_answer(pair, server):  # noqa: F811
    browser, outside = pair
    client_id = register(outside)
    _, challenge = pkce()
    asked = question(client_id, challenge, server)
    shown = post(browser, "/api/connect/question", asked).json()
    assert shown["client"] == "Example Assistant" and shown["goes_to"] == "assistant.example"
    elsewhere = {**asked, "redirect_uri": "https://evil.example/callback"}
    assert post(browser, "/api/connect/question", elsewhere).status_code == 422
    assert post(browser, "/api/connect/answer", {**elsewhere, "allow": True}).status_code == 422
    declined = post(browser, "/api/connect/answer", {**asked, "allow": False}).json()["redirect"]
    assert "error=access_denied" in declined and "code=" not in declined
    plain = post(
        browser, "/api/connect/answer", {**asked, "code_challenge_method": "plain", "allow": True}
    ).json()["redirect"]
    assert "error=invalid_request" in plain
    other = post(
        browser, "/api/connect/answer", {**asked, "resource": "https://other.example/mcp", "allow": True}
    ).json()["redirect"]
    assert "error=invalid_target" in other
    assert outside.post("/api/connect/answer", json={**asked, "allow": True}).status_code in (401, 403)
    for bad in ("http://assistant.example/callback", "javascript:alert(1)", "https://u:p@a.example/", "x"):
        refused = outside.post("/api/connect/register", json={"redirect_uris": [bad]})
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_redirect_uri"


def test_a_program_on_this_computer_may_use_any_port(pair, server):  # noqa: F811
    browser, outside = pair
    client_id = register(outside, "http://localhost/callback")
    _, challenge = pkce()
    asked = question(client_id, challenge, server, redirect="http://localhost:3118/callback")
    assert post(browser, "/api/connect/question", asked).json()["on_this_computer"] is True
    assert (
        post(
            browser, "/api/connect/question", {**asked, "redirect_uri": "http://localhost:3118/other"}
        ).status_code
        == 422
    )


def test_turning_the_door_off_closes_every_connection(pair, server):  # noqa: F811
    browser, outside = pair
    client_id, form = sign_in(browser, outside, server)
    tokens = exchange(outside, form).json()
    allow_assistants(browser, False)
    assert rpc(outside, tokens["access_token"], "tools/list").status_code == 401
    allow_assistants(browser)
    renewal = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": tokens["refresh_token"],
    }
    assert exchange(outside, renewal).json()["error"] == "invalid_grant"
    # An ordinary token also needs the owner's permission to come through this door.
    made = post(
        browser, "/api/household/tokens", {"label": "Desktop", "scopes": ["read"], "expires_days": 7}
    ).json()["token"]
    assert rpc(outside, made, "tools/list").status_code == 200
    allow_assistants(browser, False)
    assert rpc(outside, made, "tools/list").status_code == 403


def test_both_forms_of_the_protocol(pair, server):  # noqa: F811
    browser, outside = pair
    token = post(
        browser, "/api/household/tokens", {"label": "Desktop", "scopes": ["read"], "expires_days": 7}
    ).json()["token"]
    hello = rpc(
        outside,
        token,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
    ).json()["result"]
    assert hello["protocolVersion"] == "2025-06-18" and hello["capabilities"] == {"tools": {}}
    newer = rpc(outside, token, "initialize", {"protocolVersion": "2031-01-01"}).json()["result"]
    assert newer["protocolVersion"] == "2025-11-25"
    ready = outside.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"Authorization": "Bearer " + token},
    )
    assert ready.status_code == 202 and not ready.content
    assert rpc(outside, token, "ping").json()["result"] == {}
    meta = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    }
    found = rpc(outside, token, "server/discover", meta, **{"MCP-Protocol-Version": "2026-07-28"}).json()
    assert found["result"]["resultType"] == "complete"
    assert "2026-07-28" in found["result"]["supportedVersions"]
    listed = rpc(outside, token, "tools/list", meta).json()["result"]
    assert listed["cacheScope"] == "private" and listed["ttlMs"] > 0
    clash = rpc(outside, token, "tools/list", meta, **{"MCP-Protocol-Version": "2025-11-25"})
    assert clash.status_code == 400 and clash.json()["error"]["code"] == -32020
    old = rpc(outside, token, "tools/list", **{"MCP-Protocol-Version": "1900-01-01"})
    assert old.status_code == 400 and old.json()["error"]["code"] == -32022
    assert rpc(outside, token, "resources/list").status_code == 404
    headers = {"Authorization": "Bearer " + token}
    assert outside.get("/mcp", headers=headers).status_code == 405
    assert outside.delete("/mcp", headers=headers).status_code == 405
    assert outside.post("/mcp", content=b"{", headers=headers).json()["error"]["code"] == -32700
    assert rpc(outside, token, "ping", Origin="https://evil.example").status_code == 403
    assert rpc(outside, token, "ping", Origin="https://claude.ai").status_code == 200


def test_a_desktop_program_connects_through_the_bridge(pair, server):  # noqa: F811
    browser, _ = pair
    token = post(
        browser, "/api/household/tokens", {"label": "Desktop", "scopes": ["read"], "expires_days": 7}
    ).json()["token"]
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    talk = "".join(json.dumps(line) + "\n" for line in lines)
    command = [sys.executable, "scripts/mcp_bridge.py", "--url", server]
    done = subprocess.run(
        command, input=talk, env={"HOUSEHOLD_API_TOKEN": token}, capture_output=True, text=True, timeout=30
    )
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    assert [answer["id"] for answer in answers] == [1, 2]
    assert len(answers[1]["result"]["tools"]) == 2
    wrong = subprocess.run(
        command, input=talk, env={"HOUSEHOLD_API_TOKEN": "hh_x"}, capture_output=True, text=True, timeout=30
    )
    assert "revoked" in json.loads(wrong.stdout.splitlines()[0])["error"]["message"]
