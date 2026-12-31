"""Real HTTP through Rust routing + Django middleware, not a mocked request object."""

import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from tests.sample_space import SAMPLE

SETTINGS = {
    "DJANGO_SETTINGS_MODULE": "config.settings",
    "DJANGO_DEBUG": "true",
    "HOUSEHOLD_REGISTRATION": "true",
}


class Address(str):
    """Where the server listens, with the settings its worker needs and the log it writes."""

    def __new__(cls, url, env, log):
        address = super().__new__(cls, url)
        address.env, address.log = env, log
        return address


@pytest.fixture(scope="module")
def server(request, tmp_path_factory):
    """Give other settings with @pytest.mark.parametrize("server", [{...}], indirect=True)."""
    directory = tmp_path_factory.mktemp("http")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        **os.environ,
        **SETTINGS,
        **getattr(request, "param", {}),
        "DATABASE_URL": f"sqlite:///{directory / 'http.sqlite3'}",
    }
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"], env=env, check=True, capture_output=True
    )
    with (directory / "server.log").open("w") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "manage.py",
                "runbolt",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-admin",
            ],
            env=env,
            stdout=log,
            stderr=log,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                try:
                    if httpx.get(url + "/api/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail((directory / "server.log").read_text())
            yield Address(url, env, directory / "server.log")
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def post(client, path, data, origin=None):
    return client.post(
        path,
        json=data,
        headers={
            "X-CSRFToken": client.cookies.get("csrftoken", ""),
            "Origin": origin or str(client.base_url).rstrip("/"),
        },
    )


def create(client, name):
    assert client.get("/api/auth/session").status_code == 200
    result = post(
        client,
        "/api/auth/register",
        {
            "username": name,
            "password": "Test-only-password-987!",
            "name": name,
            "household_name": name + " home",
        },
    )
    assert result.status_code == 200, result.text


def test_real_session_csrf_crud_undo_and_logout(server):
    with httpx.Client(base_url=server) as client:
        assert client.get("/api/state").status_code == 401
        create(client, "owner")
        assert "sessionid" in client.cookies
        assert client.get("/api/auth/session").json()["registration_enabled"] is True
        assert client.get("/api/state").json()["household"]["version"] == 0
        payload = {**SAMPLE, "idempotency_key": "http-example"}
        assert client.post("/api/templates/apply", json=payload).status_code == 403
        assert post(client, "/api/templates/apply", payload, origin="https://evil.example").status_code == 403
        result = post(client, "/api/templates/apply", payload)
        assert result.status_code == 200, result.text
        assert post(client, "/api/templates/apply", payload).json() == result.json()
        assert post(client, "/api/query", {"type_key": "vehicle"}).json()["total"] == 1
        invalid = post(
            client,
            "/api/changes",
            {
                "expected_version": 1,
                "idempotency_key": "http-unknown",
                "summary": "Invalid",
                "operations": [{"op": "run_code", "code": "x"}],
            },
        )
        assert invalid.status_code == 422
        revert = post(
            client,
            f"/api/changes/{result.json()['changes'][0]['id']}/undo",
            {"expected_version": 1, "idempotency_key": "http-undo"},
        )
        assert revert.status_code == 200, revert.text
        assert client.get("/api/state").json()["resources"] == []
        cookie = client.cookies.get("sessionid")
        assert post(client, "/api/auth/logout", {}).status_code == 200
        assert client.get("/api/state").status_code == 401
        client.cookies.set("sessionid", cookie)
        assert client.get("/api/state").status_code == 401


def test_two_households_cannot_observe_each_other(server):
    with httpx.Client(base_url=server) as a, httpx.Client(base_url=server) as b:
        create(a, "alpha")
        create(b, "beta")
        assert (
            post(a, "/api/templates/apply", {**SAMPLE, "idempotency_key": "alpha-example"}).status_code == 200
        )
        assert b.get("/api/state").json()["resources"] == []
        assert b.get("/api/history").json()["items"] == []
        assert post(b, "/api/query", {"type_key": "vehicle"}).status_code == 404


def test_a_repeating_reminder_is_done_over_http_by_its_own_reader_only(server):
    fields = [
        {"key": "title", "label": "Title", "kind": "text"},
        {"key": "last", "label": "Last", "kind": "date"},
    ]
    rule = {
        "label": "Water",
        "type_key": "plant",
        "schedule": "every",
        "every": {"count": 3, "unit": "day"},
        "date_field": "last",
    }
    kind = {"label": "Plant", "plural": "Plants", "title_field": "title", "fields": fields}
    with httpx.Client(base_url=server) as a, httpx.Client(base_url=server) as b:
        create(a, "gardener")
        create(b, "neighbour")
        change = {
            "expected_version": 0,
            "idempotency_key": "http-plants",
            "summary": "Plants",
            "operations": [
                {"op": "schema.put_type", "key": "plant", "definition": kind},
                {
                    "op": "records.create",
                    "key": "fern",
                    "type_key": "plant",
                    "data": {"title": "Fern", "last": "2026-01-01"},
                },
                {"op": "workflow.put", "key": "water", "definition": rule},
            ],
        }
        result = post(a, "/api/changes", change)
        assert result.status_code == 200, result.text
        subprocess.run([sys.executable, "manage.py", "run_worker", "--once"], env=server.env, check=True)
        [note] = a.get("/api/notifications").json()["items"]
        assert (note["title"], note["action"], note["label"]) == ("Fern", "done", "Water")
        path = f"/api/notifications/{note['id']}/done"
        assert a.post(path).status_code == 403
        assert post(b, path, {}).status_code == 404
        done = post(a, path, {})
        assert done.status_code == 200, done.text
        assert done.json()["title"] == "Fern" and done.json()["next"] > note["due"]
        assert a.get("/api/notifications").json()["items"] == []
        assert post(a, path, {}).json()["error"]["code"] == "reminder_moved"
        assert a.get("/api/history").json()["items"][0]["id"] == done.json()["change"]["id"]


def test_browser_security_headers_and_schema(server):
    with httpx.Client(base_url=server) as client:
        result = client.get("/api/health")
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["x-content-type-options"] == "nosniff"
        assert result.headers["x-frame-options"] == "DENY"
        assert client.get("/api/schema").status_code == 401
