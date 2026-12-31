"""Real Bolt/CSRF upload boundary, with only the internal speech engine stubbed."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import pytest
from test_http import create
from test_http import server as app_server

CALLS = []


class SpeechStub(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        CALLS.append(self.rfile.read(int(self.headers["Content-Length"])))
        data = json.dumps(
            {"text": "Add milk to groceries.", "language": "en", "duration_seconds": 2.5}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def server(request, tmp_path_factory):
    speech = ThreadingHTTPServer(("127.0.0.1", 0), SpeechStub)
    thread = threading.Thread(target=speech.serve_forever, daemon=True)
    thread.start()
    try:
        with patch.dict(os.environ, {"SPEECH_BASE_URL": f"http://127.0.0.1:{speech.server_port}"}):
            yield from app_server.__wrapped__(request, tmp_path_factory)
    finally:
        speech.shutdown()
        speech.server_close()
        thread.join(timeout=3)


def headers(client):
    return {
        "Content-Type": "audio/webm;codecs=opus",
        "X-CSRFToken": client.cookies.get("csrftoken", ""),
        "Origin": str(client.base_url).rstrip("/"),
    }


def test_audio_requires_session_and_csrf_and_preserves_data(server):
    with httpx.Client(base_url=server) as client:
        assert client.get("/api/agent/speech").status_code == 401
        client.get("/api/auth/session")
        before = len(CALLS)
        assert (
            client.post("/api/agent/transcribe", content=b"clip", headers=headers(client)).status_code == 401
        )
        assert len(CALLS) == before
        create(client, "voiceowner")
        assert client.get("/api/agent/speech").json()["enabled"] is True
        assert client.post("/api/agent/transcribe", content=b"clip").status_code == 403
        h = headers(client)
        assert (
            client.post(
                "/api/agent/transcribe", content=b"clip", headers={**h, "Origin": "https://evil.test"}
            ).status_code
            == 403
        )
        payload = b"valid-stub-audio" * 200_000  # 3 MB, a minute or two of speech
        result = client.post("/api/agent/transcribe", content=payload, headers=h)
        assert result.status_code == 200, result.text
        assert result.json()["text"] == "Add milk to groceries."
        assert result.headers["cache-control"] == "no-store"
        assert CALLS[-1] == payload
        assert client.get("/api/state").json()["household"]["version"] == 0
        # The transcript is reviewed input; only sending an agent command may write.
        assert client.get("/api/agent/history").json()["items"] == []


def test_audio_limits_do_not_expand_json_or_bypass_household_guard(server):
    with httpx.Client(base_url=server) as client:
        create(client, "voicelimits")
        h = headers(client)
        before = len(CALLS)
        result = client.post("/api/agent/transcribe", content=b"x", headers={**h, "X-Household-ID": "wrong"})
        assert result.status_code == 409, result.text
        assert len(CALLS) == before
        assert client.post("/api/changes", content=b"x" * 262145, headers=h).status_code == 413
        assert (
            client.post("/api/agent/transcribe", content=b"x" * (8 * 1024 * 1024 + 1), headers=h).status_code
            == 413
        )
