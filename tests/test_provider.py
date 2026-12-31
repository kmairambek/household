from unittest.mock import patch

import httpx
import pytest

from household.agent import bounded_json, call_model
from household.kernel import KernelError


@pytest.mark.parametrize(
    "url,origin,key",
    [
        ("https://gateway.example/v1", "", "x" * 40),
        ("https://other.example/v1", "https://gateway.example", "x" * 40),
        ("http://gateway.example/v1", "http://gateway.example", "x" * 40),
        ("https://gateway.example/v1", "https://gateway.example", ""),
        ("https://gateway.example.evil/v1", "https://gateway.example", "x" * 40),
    ],
)
def test_remote_local_gateway_requires_exact_https_origin_and_key(settings, url, origin, key):
    settings.AI_LOCAL_BASE_URL = url
    settings.AI_LOCAL_REMOTE_ORIGIN = origin
    settings.AI_LOCAL_API_KEY = key
    with patch("household.agent.httpx.Client") as client, pytest.raises(KernelError):
        call_model([], {"provider": "local", "model": "qwen3:4b"})
    client.assert_not_called()


def test_remote_gateway_authenticates_metadata_and_inference(settings):
    settings.AI_LOCAL_BASE_URL = "https://gateway.example/v1"
    settings.AI_LOCAL_REMOTE_ORIGIN = "https://gateway.example"
    settings.AI_LOCAL_API_KEY = "test-gateway-" + "x" * 32
    requests = []

    def handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer " + settings.AI_LOCAL_API_KEY
        return httpx.Response(
            200, json={} if request.url.path == "/api/show" else {"message": {"content": "{}"}}
        )

    with patch(
        "household.agent.httpx.Client", return_value=httpx.Client(transport=httpx.MockTransport(handler))
    ):
        assert call_model([], {"provider": "local", "model": "qwen3:4b"}) == "{}"
    assert [r.url.path for r in requests] == ["/api/show", "/api/chat"]


def test_gateway_key_is_not_sent_to_loopback(settings):
    from household.agent import provider_endpoint, provider_headers

    settings.AI_LOCAL_BASE_URL = "http://127.0.0.1:11434/v1"
    settings.AI_LOCAL_REMOTE_ORIGIN = "https://gateway.example"
    settings.AI_LOCAL_API_KEY = "x" * 40
    assert provider_headers("local", provider_endpoint("local")) == {}


def test_local_rejects_cloud_model_name_before_network(settings):
    settings.AI_PROVIDER = "local"
    settings.AI_MODEL = "example:cloud"
    with patch("household.agent.httpx.Client") as client:
        with pytest.raises(KernelError):
            call_model([])
        client.assert_not_called()


def test_local_remote_alias_is_rejected_before_household_context_is_sent(settings):
    settings.AI_PROVIDER = "local"
    settings.AI_MODEL = "innocent-name"
    settings.AI_BASE_URL = "http://localhost:11434/v1"
    requested = []

    def handler(request):
        requested.append(request.url.path)
        return httpx.Response(200, json={"remote_model": "other", "remote_host": "https://provider.example"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("household.agent.httpx.Client", return_value=client):
        with pytest.raises(KernelError):
            call_model([{"role": "user", "content": "private context"}])
    assert requested == ["/api/show"]


def test_cloud_plain_http_is_rejected(settings):
    settings.AI_PROVIDER = "cloud"
    settings.AI_BASE_URL = "http://provider.example/v1"
    with patch("household.agent.httpx.Client") as client:
        with pytest.raises(KernelError):
            call_model([])
        client.assert_not_called()


def test_trickling_provider_cannot_extend_response_budget_indefinitely():
    class SlowResponse:
        def raise_for_status(self):
            pass

        def iter_bytes(self):
            yield b'{"value":'
            yield b"1"
            yield b"}"

    with patch("household.agent.time.monotonic", side_effect=[1, 2, 4]):
        with pytest.raises(KernelError) as exc:
            bounded_json(SlowResponse(), deadline=3)
    assert exc.value.code == "provider_timeout"
