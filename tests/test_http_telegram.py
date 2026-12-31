"""Signed Telegram launches through actual Bolt routing and Django middleware.

The server has an isolated database and fixture bot identity. No worker runs and
no call to Telegram is made; webhook assertions inspect the durable inbox.
"""

import os
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.parse import parse_qsl, quote, urlencode

import httpx
import pytest
from telegram_fixtures import BOT_TOKEN, WEBHOOK_SECRET, sign_init_data
from test_http import create, post

from tests.sample_space import SAMPLE


@pytest.fixture
def telegram_http(tmp_path, request):
    mode = getattr(request, "param", "polling")
    database = tmp_path / "telegram.sqlite3"
    logfile = tmp_path / "server.log"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_DEBUG": "false" if mode == "webhook" else "true",
        "DJANGO_SECRET_KEY": "http-fixture-only-secret-0123456789abcdefghijklmnopqrstuvwxyz0123456789",
        "HOUSEHOLD_TESTING": "1",
        "HOUSEHOLD_REGISTRATION": "true",
        "AI_PROVIDER": "mock",
        "HOUSEHOLD_ALLOW_SIMULATOR": "true",
        "ATTACHMENTS_ENABLED": "true",
        "ATTACHMENT_ROOT": str(tmp_path / "files"),
        "FILE_SCANNER": "off",
        "DATABASE_URL": "sqlite:///" + str(database),
        "TELEGRAM_MODE": mode,
        "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
        "TELEGRAM_BOT_USERNAME": "household_fixture_bot",
        "TELEGRAM_APP_NAME": "household",
        "TELEGRAM_WEBHOOK_SECRET": WEBHOOK_SECRET,
        "SITE_ADDRESS": "https://family.example.com",
        "PYTHONUNBUFFERED": "1",
    }
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"],
        env=env,
        check=True,
        capture_output=True,
        timeout=30,
    )
    with logfile.open("w") as log:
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
                    if (
                        httpx.get(
                            url + "/api/health", headers={"X-Forwarded-Proto": "https"}, timeout=1
                        ).status_code
                        == 200
                    ):
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail(logfile.read_text())
            yield {"url": url, "database": database, "log": logfile}
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def launch(client, user_id=987654321, **extra):
    signed = sign_init_data(
        user={"id": user_id, "first_name": "Telegram tester", "language_code": "en"}, **extra
    )
    result = client.post("/api/telegram/session", json={"init_data": signed})
    assert result.status_code == 200, result.text
    assert "set-cookie" not in result.headers
    return signed, result.json()


def test_bearer_isolates_browser_cookie_allows_csrf_free_writes_and_revokes_canonical_launch(telegram_http):
    with (
        httpx.Client(base_url=telegram_http["url"]) as owner,
        httpx.Client(base_url=telegram_http["url"]) as other,
        httpx.Client(base_url=telegram_http["url"]) as mini,
    ):
        create(owner, "telegramowner")
        create(other, "otherbrowser")
        home = owner.get("/api/account").json()["active_household_id"]
        signed, session = launch(mini, start_param="h_" + home)
        assert session["linked"] is False and session["start_param"] == "h_" + home
        linked = mini.post(
            "/api/telegram/link",
            json={
                "ticket": session["ticket"],
                "username": "telegramowner",
                "password": "Test-only-password-987!",
            },
        )
        assert linked.status_code == 200, linked.text
        assert "set-cookie" not in linked.headers
        token = linked.json()["token"]
        mini.headers["Authorization"] = "Bearer " + token
        # A conflicting, valid cookie must never select a different user/household.
        mini.cookies.update(other.cookies)
        state = mini.get("/api/state")
        assert state.status_code == 200 and state.json()["household"]["id"] == home
        session_response = mini.get("/api/auth/session")
        assert session_response.status_code == 200 and session_response.json()["csrf_token"] == ""
        assert "set-cookie" not in session_response.headers
        change = mini.post("/api/templates/apply", json={**SAMPLE, "idempotency_key": "tg-http-garage"})
        assert change.status_code == 200, change.text
        assert "set-cookie" not in change.headers
        assert mini.post("/api/query", json={"type_key": "vehicle"}).json()["total"] == 1
        # A picture cannot send the bearer token, so its address carries proof for that one file.
        size = {"filename": "note.txt", "size": 5, "idempotency_key": "tg-upload-key"}
        path = f"/api/files/uploads/{mini.post('/api/files/uploads', json=size).json()['id']}"
        assert mini.post(f"{path}/parts", content=b"hello", headers={"X-Upload-Offset": "0"}).json() == {
            "received": 5
        }
        file = mini.post(f"{path}/finish", json={}).json()["file"]
        with httpx.Client(base_url=telegram_http["url"]) as picture:
            address = f"/api/files/{file['key']}/view"
            assert picture.get(address).status_code == 401
            shown = picture.get(address, params={"ticket": file["ticket"]})
            assert shown.content == b"hello" and "set-cookie" not in shown.headers
            wrong = f"/api/files/file_{'0' * 32}/view"
            assert picture.get(wrong, params={"ticket": file["ticket"]}).status_code == 401
            assert picture.get(address, params={"ticket": file["ticket"][:-1]}).status_code == 401
        # Browser mutations still require CSRF even after Telegram has written.
        assert owner.post("/api/query", json={"type_key": "vehicle"}).status_code == 403
        sessions = owner.get("/api/account/sessions").json()["items"]
        device = next(item for item in sessions if item["channel"] == "telegram")
        assert device["expires_at"] and not device["current"]
        assert post(owner, f"/api/account/sessions/{device['id']}/revoke", {}).status_code == 200
        assert mini.get("/api/state").status_code == 401
        assert mini.get(address, params={"ticket": file["ticket"]}).status_code == 401
        # Same verified signature with another serialization is the same revoked launch.
        reordered = urlencode(list(reversed(parse_qsl(signed))), quote_via=quote)
        result = mini.post("/api/telegram/session", json={"init_data": reordered})
        assert result.status_code == 401 and result.json()["error"]["code"] == "telegram_launch_revoked"
        assert owner.get("/api/state").status_code == 200
        logs = telegram_http["log"].read_text()
        for secret in [signed, token, session["ticket"], BOT_TOKEN, "Test-only-password-987!"]:
            assert secret not in logs


def test_invited_passwordless_member_joins_same_household_without_cookies(telegram_http):
    with (
        httpx.Client(base_url=telegram_http["url"]) as owner,
        httpx.Client(base_url=telegram_http["url"]) as mini,
    ):
        create(owner, "inviteowner")
        home = owner.get("/api/account").json()["active_household_id"]
        invite = post(owner, "/api/household/invites", {"role": "viewer"}).json()["token"]
        _, initial = launch(mini, start_param="inv_" + invite)
        joined = mini.post(
            "/api/telegram/join",
            json={"ticket": initial["ticket"], "invite_token": invite, "name": "Invited viewer"},
        )
        assert joined.status_code == 200, joined.text
        assert "set-cookie" not in joined.headers
        mini.headers["Authorization"] = "Bearer " + joined.json()["token"]
        account = mini.get("/api/account").json()
        assert account["active_household_id"] == home and account["user"]["has_password"] is False
        assert account["households"][0]["role"] == "viewer"
        assert mini.get("/api/state").status_code == 200
        assert (
            mini.post("/api/templates/apply", json={**SAMPLE, "idempotency_key": "viewer-denied"}).status_code
            == 403
        )
        assert mini.post("/api/telegram/unlink", json={}).status_code == 409
        _, second = launch(mini, user_id=987654322)
        replay = mini.post(
            "/api/telegram/join", json={"ticket": second["ticket"], "invite_token": invite, "name": "Replay"}
        )
        assert replay.status_code == 400
        assert not mini.cookies


def test_invalid_and_stale_signed_launches_cannot_create_sessions(telegram_http):
    with httpx.Client(base_url=telegram_http["url"]) as client:
        signed = sign_init_data()
        expired = sign_init_data(auth_date=int(time.time()) - 601)
        future = sign_init_data(auth_date=int(time.time()) + 120)
        for value in [signed.replace("987654321", "987654322"), expired, future, signed + "&auth_date=1"]:
            response = client.post("/api/telegram/session", json={"init_data": value})
            assert response.status_code == 401, response.text
            assert "set-cookie" not in response.headers
        with sqlite3.connect(telegram_http["database"]) as db:
            assert db.execute("SELECT count(*) FROM household_devicesession").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM household_telegramlinktoken").fetchone()[0] == 0


def test_mini_app_assistant_uses_original_device_without_requiring_bot_dm(telegram_http):
    with (
        httpx.Client(base_url=telegram_http["url"]) as browser,
        httpx.Client(base_url=telegram_http["url"]) as mini,
    ):
        create(browser, "miniagent")
        _, initial = launch(mini)
        response = mini.post(
            "/api/telegram/link",
            json={
                "ticket": initial["ticket"],
                "username": "miniagent",
                "password": "Test-only-password-987!",
            },
        )
        assert response.status_code == 200, response.text
        mini.headers["Authorization"] = "Bearer " + response.json()["token"]
        with sqlite3.connect(telegram_http["database"]) as db:
            assert db.execute("SELECT dm_chat_id FROM household_telegramaccount").fetchone()[0] is None
        response = mini.post(
            "/api/agent/turn", json={"message": "Use dark mode", "idempotency_key": "mini-http-dark-mode"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["simulator"] is True
        assert response.json()["change"]["version"] == 1
        assert "set-cookie" not in response.headers
        with sqlite3.connect(telegram_http["database"]) as db:
            assert db.execute("SELECT count(*) FROM household_changeset").fetchone()[0] == 1
        assert mini.post("/api/auth/logout", json={}).status_code == 200
        assert mini.get("/api/state").status_code == 401
        with sqlite3.connect(telegram_http["database"]) as db:
            revoked = db.execute(
                "SELECT revoked_at FROM household_devicesession WHERE channel='telegram'"
            ).fetchone()[0]
            assert revoked is not None


@pytest.mark.parametrize("telegram_http", ["webhook"], indirect=True)
def test_webhook_authentication_durable_deduplication_and_size_limit(telegram_http):
    with httpx.Client(base_url=telegram_http["url"], headers={"X-Forwarded-Proto": "https"}) as client:
        body = {
            "update_id": 42,
            "message": {
                "from": {"id": 987654321},
                "chat": {"id": 987654321, "type": "private"},
                "text": "private transcript fixture",
            },
        }
        assert client.post("/api/telegram/webhook", json=body).status_code == 403
        client.headers["X-Telegram-Bot-Api-Secret-Token"] = WEBHOOK_SECRET
        for _ in range(2):
            result = client.post("/api/telegram/webhook", json=body)
            assert result.status_code == 200 and result.json() == {"ok": True}
            assert "set-cookie" not in result.headers
        assert client.post("/api/telegram/webhook", content=b"{").status_code == 400
        assert client.post("/api/telegram/webhook", content=b"x" * (256 * 1024 + 1)).status_code == 413
        with sqlite3.connect(telegram_http["database"]) as db:
            rows = db.execute("SELECT status, payload_encrypted FROM household_telegramupdate").fetchall()
            assert len(rows) == 1 and rows[0][0] == "pending"
            assert body["message"]["text"] not in rows[0][1]
            assert db.execute("SELECT count(*) FROM household_agentturn").fetchone()[0] == 0
        logs = telegram_http["log"].read_text()
        assert WEBHOOK_SECRET not in logs and body["message"]["text"] not in logs
