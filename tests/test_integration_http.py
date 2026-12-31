"""Bearer integrations work without cookies and cannot borrow a browser session."""

import json
import os
import subprocess
import sys

import httpx
from test_http import create, post, server  # noqa: F401


def test_inbound_sdk_bearer_scopes_tenant_isolation_and_revocation(server):  # noqa: F811
    with httpx.Client(base_url=server) as browser, httpx.Client(base_url=server) as external:
        create(browser, "bridge-owner")
        token_result = post(
            browser,
            "/api/household/tokens",
            {"label": "Test agent", "scopes": ["read", "write"], "expires_days": 7},
        )
        assert token_result.status_code == 200, token_result.text
        token = token_result.json()["token"]
        external.headers["Authorization"] = "Bearer " + token
        state = external.get("/api/integration/v1/state")
        assert state.status_code == 200, state.text
        assert external.get("/api/state").status_code == 401
        payload = {
            "expected_version": 0,
            "idempotency_key": "integration-http-test",
            "summary": "External agent set a theme",
            "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
        }
        applied = external.post("/api/integration/v1/changes", json=payload)
        assert applied.status_code == 200, applied.text
        assert external.post("/api/integration/v1/changes", json=payload).json() == applied.json()
        assert browser.get("/api/state").json()["household"]["version"] == 1
        assert browser.post("/api/integration/v1/changes", json=payload).status_code == 401
        assert external.post("/api/changes", json=payload).status_code == 403
        readonly = post(
            browser, "/api/household/tokens", {"label": "Reader", "scopes": ["read"], "expires_days": 7}
        )
        external.headers["Authorization"] = "Bearer " + readonly.json()["token"]
        assert external.post("/api/integration/v1/changes", json=payload).status_code == 403
        external.headers["Authorization"] = "Bearer " + token
        revoked = post(browser, f"/api/household/tokens/{token_result.json()['id']}/revoke", {})
        assert revoked.status_code == 200, revoked.text
        assert external.get("/api/integration/v1/state").status_code == 401


def test_cli_retries_normalized_contract_defaults_without_duplicate_commit(server, tmp_path):  # noqa: F811
    with httpx.Client(base_url=server) as browser:
        create(browser, "cli-bridge-owner")
        token = post(
            browser, "/api/household/tokens", {"label": "CLI", "scopes": ["read", "write"], "expires_days": 1}
        ).json()["token"]
        path = tmp_path / "plan.json"
        path.write_text(
            json.dumps({"summary": "CLI theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]})
        )
        args = [sys.executable, "scripts/agent_bridge.py", str(path), "--url", server]
        env = {**os.environ, "HOUSEHOLD_API_TOKEN": token}
        first = json.loads(subprocess.check_output(args, env=env))
        assert json.loads(subprocess.check_output(args, env=env)) == first
        assert browser.get("/api/state").json()["household"]["version"] == 1
        path.write_text(
            json.dumps(
                {"summary": "Different intent", "operations": [{"op": "ui.set_theme", "scheme": "light"}]}
            )
        )
        assert subprocess.run(args, env=env, capture_output=True).returncode != 0
        assert browser.get("/api/state").json()["household"]["version"] == 1
