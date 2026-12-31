import threading
from unittest.mock import patch

import httpx
import pytest

from scripts.model_gateway import Gateway, chat_payload


def test_gateway_forces_bounded_local_inference():
    data = chat_payload(
        {
            "model": "qwen3:4b",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
            "think": True,
            "options": {"num_ctx": 1000000},
        },
        ["qwen3:4b"],
    )
    assert data["stream"] is False and data["think"] is False
    assert data["options"]["num_ctx"] == 16384
    with pytest.raises(ValueError):
        chat_payload({**data, "model": "remote:cloud"}, ["qwen3:4b"])


def test_gateway_denies_anonymous_management_and_unlisted_models():
    server = Gateway(("127.0.0.1", 0), "test-key-" + "x" * 32, ["qwen3:4b"])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with (
            patch("scripts.model_gateway.Handler.upstream") as upstream,
            httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}",
                trust_env=False,
            ) as client,
        ):
            assert client.get("/api/tags").status_code == 401
            client.headers["Authorization"] = "Bearer " + server.token
            assert client.post("/api/pull", json={"model": "qwen3:4b"}).status_code == 404
            assert client.post("/api/chat", json={"model": "remote:cloud"}).status_code == 502
            upstream.assert_not_called()
            upstream.return_value = {"models": [{"name": "qwen3:4b"}, {"name": "other-private-model"}]}
            assert client.get("/api/tags").json() == {"models": [{"name": "qwen3:4b"}]}
            upstream.return_value = {"remote_host": "https://cloud.example"}
            assert client.post("/api/show", json={"model": "qwen3:4b"}).status_code == 502
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
