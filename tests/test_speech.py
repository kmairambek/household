"""Audio boundary and access rechecks; no model download or native media execution."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from household import api as household_api
from household import speech
from household.kernel import KernelError

VALID_TRANSCRIPT = {"text": "  Add milk to our shopping list.  ", "language": "en", "duration_seconds": 2.5}


@pytest.fixture
def service(settings, monkeypatch):
    settings.SPEECH_BASE_URL = "http://speech:8091"
    original_client = httpx.AsyncClient
    calls = []
    options = []

    def install(handler):
        def capture(request):
            calls.append(request)
            return handler(request)

        def client_factory(**kwargs):
            options.append(kwargs)
            return original_client(transport=httpx.MockTransport(capture), **kwargs)

        monkeypatch.setattr(speech.httpx, "AsyncClient", client_factory)
        return calls, options

    return install


def transcribe(body=b"test-only-audio", content_type="audio/wav"):
    return asyncio.run(speech.transcribe_audio(body, content_type))


def test_transcription_uses_only_configured_local_service_and_trimmed_schema(service):
    calls, options = service(lambda _: httpx.Response(200, json=VALID_TRANSCRIPT))
    result = transcribe(content_type="Audio/WebM;codecs=opus")
    assert result == {
        **VALID_TRANSCRIPT,
        "text": VALID_TRANSCRIPT["text"].strip(),
        "expected_language": None,
        "language_mismatch": False,
    }
    assert len(calls) == 1
    assert str(calls[0].url) == "http://speech:8091/transcribe"
    assert calls[0].content == b"test-only-audio"
    assert calls[0].headers["content-type"] == "audio/webm"
    assert "authorization" not in calls[0].headers and "cookie" not in calls[0].headers
    assert options[0]["trust_env"] is False and options[0]["follow_redirects"] is False


@pytest.mark.parametrize("body", [b"", b"x" * (speech.MAX_AUDIO_BYTES + 1)])
def test_audio_size_rejected_before_outbound_request(service, body):
    calls, _ = service(lambda _: pytest.fail("Oversized audio must never reach the service"))
    with pytest.raises(KernelError) as exc:
        transcribe(body)
    assert (exc.value.code, exc.value.status) == ("audio_size", 413)
    assert calls == []


def test_unsupported_media_type_rejected_before_outbound_request(service):
    calls, _ = service(lambda _: pytest.fail("Unsupported media must never reach the service"))
    with pytest.raises(KernelError) as exc:
        transcribe(content_type="text/html")
    assert (exc.value.code, exc.value.status) == ("audio_type", 415)
    assert calls == []


@pytest.mark.parametrize(
    "base",
    [
        "https://outside.example",
        "http://speech:8091/private",
        "http://user:password@speech:8091",
        "http://speech:8091?secret=value",
        "http://speech:8091#fragment",
        "http://[",
        "http://speech:badport",
        "http://speech:99999",
        "http://speech:0",
    ],
)
def test_speech_endpoint_rejects_unapproved_destinations(settings, base):
    settings.SPEECH_BASE_URL = base
    with pytest.raises(KernelError) as exc:
        speech.speech_endpoint()
    assert (exc.value.code, exc.value.status) == ("speech_config", 503)


def test_disabled_service_does_not_send_audio(settings, service):
    calls, _ = service(lambda _: pytest.fail("Disabled speech must not send audio"))
    settings.SPEECH_BASE_URL = ""
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == ("speech_disabled", 503)
    assert calls == []


@pytest.mark.parametrize(
    "status,code,public_status",
    [
        (429, "speech_busy", 429),
        (400, "invalid_audio", 422),
        (413, "invalid_audio", 422),
        (415, "invalid_audio", 422),
        (422, "invalid_audio", 422),
        (302, "speech_unavailable", 503),
        (500, "speech_unavailable", 503),
    ],
)
def test_provider_statuses_map_to_safe_errors_without_leaking_response(service, status, code, public_status):
    calls, _ = service(
        lambda _: httpx.Response(
            status, text="sensitive provider diagnostics", headers={"location": "https://outside.example"}
        )
    )
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == (code, public_status)
    assert "sensitive" not in exc.value.message
    assert len(calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        b"\xff\xfe",
        b"[]",
        b'{"text":"hello","language":"en","duration_seconds":NaN}',
        b'{"text":"hello","language":"en","duration_seconds":121.0}',
        b'{"text":"hello","language":"en","duration_seconds":2.5,"raw_audio":"forbidden"}',
    ],
)
def test_malformed_or_overlong_transcript_is_not_returned(service, payload):
    service(lambda _: httpx.Response(200, content=payload))
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == ("speech_response", 502)


def test_response_size_limit_and_blank_transcript(service):
    service(lambda _: httpx.Response(200, content=b"x" * 24001))
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == ("speech_response", 502)
    service(lambda _: httpx.Response(200, json={**VALID_TRANSCRIPT, "text": " \n\t "}))
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == ("no_speech", 422)


@pytest.mark.parametrize(
    "exception",
    [
        httpx.ConnectError("sensitive DNS error"),
        httpx.ReadTimeout("sensitive timeout"),
        TimeoutError("deadline"),
    ],
)
def test_network_and_total_timeout_errors_are_safe(service, exception):
    def unavailable(_):
        raise exception

    service(unavailable)
    with pytest.raises(KernelError) as exc:
        transcribe()
    assert (exc.value.code, exc.value.status) == ("speech_unavailable", 503)
    assert "sensitive" not in exc.value.message and "deadline" not in exc.value.message


class RouteCapture:
    def __init__(self):
        self.routes = {}

    def register(self, path):
        def decorator(function):
            self.routes[path] = function
            return function

        return decorator

    get = register
    post = register


def voice_route(monkeypatch, actor_resolver):
    monkeypatch.setattr(household_api, "actor_for", actor_resolver)
    monkeypatch.setattr(speech, "get_user", lambda _: SimpleNamespace(is_active=True))
    monkeypatch.setattr(speech, "resolve_locale", lambda *args, **kwargs: "ru")
    routes = RouteCapture()
    speech.register_speech_routes(routes, lambda function: function)
    request = SimpleNamespace(body=b"test-only-audio", META={"CONTENT_TYPE": "audio/wav"})
    return routes.routes["/api/agent/transcribe"], request


def test_voice_route_requires_access_before_sending_audio(monkeypatch):
    def reject(_):
        raise KernelError("unauthorized", "Sign in", 401)

    route, request = voice_route(monkeypatch, reject)
    engine = AsyncMock(return_value=VALID_TRANSCRIPT)
    monkeypatch.setattr(speech, "transcribe_audio", engine)
    with pytest.raises(KernelError) as exc:
        asyncio.run(route(request))
    assert exc.value.status == 401
    engine.assert_not_awaited()
    assert not getattr(route, "csrf_exempt", False)


def test_voice_route_rechecks_membership_before_returning_transcript(monkeypatch):
    actors = iter(
        [
            SimpleNamespace(pk=1, household_id="home", role="owner"),
            SimpleNamespace(pk=1, household_id="home", role="viewer"),
        ]
    )
    route, request = voice_route(monkeypatch, lambda _: next(actors))
    engine = AsyncMock(return_value=VALID_TRANSCRIPT)
    monkeypatch.setattr(speech, "transcribe_audio", engine)
    with pytest.raises(KernelError) as exc:
        asyncio.run(route(request))
    assert (exc.value.code, exc.value.status) == ("access_changed", 409)
    engine.assert_awaited_once()


def test_voice_route_returns_transcript_for_unchanged_authority(monkeypatch):
    actor = SimpleNamespace(pk=1, household_id="home", role="adult")
    route, request = voice_route(monkeypatch, lambda _: actor)
    engine = AsyncMock(return_value=VALID_TRANSCRIPT)
    monkeypatch.setattr(speech, "transcribe_audio", engine)
    assert asyncio.run(route(request)) == VALID_TRANSCRIPT
    engine.assert_awaited_once_with(request.body, "audio/wav", locale="ru")


@pytest.mark.parametrize(
    "mode,model,expected",
    [("auto", "base", None), ("off", "base", None), ("locale", "base", "ru"), ("auto", "base.en", "en")],
)
def test_speech_language_hint_modes_and_detected_mismatch(service, settings, mode, model, expected):
    settings.SPEECH_LANGUAGE_HINT, settings.SPEECH_MODEL = mode, model
    calls, _ = service(lambda _: httpx.Response(200, json=VALID_TRANSCRIPT))
    result = asyncio.run(speech.transcribe_audio(b"clip", "audio/wav", locale="ru-RU"))
    assert calls[0].headers.get("X-Speech-Language") == expected
    assert result["expected_language"] == "ru"
    assert result["language"] == "en"
    assert result["language_mismatch"] is True
