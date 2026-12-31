"""Authenticated local transcription. Audio is input, never an executable turn."""

import asyncio
import json
from urllib.parse import urlparse

import httpx
from django.conf import settings
from django.contrib.auth import get_user
from django_bolt import Request
from django_bolt.middleware import rate_limit
from pydantic import Field, ValidationError

from household_sdk.contracts import Contract

from .agent_api import refresh_request_session
from .db import run_db
from .kernel import fail
from .localization import resolve_locale

MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_AUDIO_SECONDS = 120
AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/aac",
    "audio/flac",
    "audio/x-flac",
    "video/webm",
    "video/mp4",
    "application/octet-stream",
}


class Transcript(Contract):
    text: str = Field(min_length=1, max_length=4000)
    language: str = Field(min_length=2, max_length=12)
    duration_seconds: float = Field(gt=0, le=MAX_AUDIO_SECONDS, allow_inf_nan=False)


def speech_endpoint():
    base = settings.SPEECH_BASE_URL.rstrip("/")
    if not base:
        fail("speech_disabled", "Voice input is not enabled on this installation.", 503)
    try:
        parsed = urlparse(base)
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Invalid port")
    except ValueError:
        fail("speech_config", "Configure a valid local speech service URL.", 503)
    if (
        parsed.scheme not in ("http", "https")
        or parsed.hostname not in ("speech", "localhost", "127.0.0.1", "::1", "host.docker.internal")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        fail("speech_config", "Configure a local speech service in installation settings.", 503)
    return base + "/transcribe"


def language_settings(locale=None):
    mode = getattr(settings, "SPEECH_LANGUAGE_HINT", "auto")
    expected = (locale or "").split("-", 1)[0].lower() or None
    # English-only models cannot honor another language. Surface this before
    # recording and report mismatch against the user's expected language.
    forced = "en" if settings.SPEECH_MODEL.endswith(".en") else expected if mode == "locale" else None
    return {"language_hint": mode, "expected_language": expected, "forced_language": forced}


async def transcribe_audio(body, content_type, locale=None):
    if not body or len(body) > MAX_AUDIO_BYTES:
        fail("audio_size", "Choose a non-empty audio clip smaller than 8 MB.", 413)
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type not in AUDIO_TYPES:
        fail("audio_type", "Use a WAV, MP3, M4A, WebM, Ogg, AAC or FLAC audio clip.", 415)
    url = speech_endpoint()
    language = language_settings(locale)
    headers = {"Content-Type": media_type}
    if language["forced_language"]:
        headers["X-Speech-Language"] = language["forced_language"]
    try:
        async with (
            asyncio.timeout(155),
            httpx.AsyncClient(
                timeout=httpx.Timeout(150, connect=3), trust_env=False, follow_redirects=False
            ) as client,
        ):
            async with client.stream("POST", url, content=body, headers=headers) as response:
                if response.status_code == 429:
                    fail("speech_busy", "Transcription is busy. Please try again shortly.", 429)
                if response.status_code in (400, 413, 415, 422):
                    fail(
                        "invalid_audio",
                        "No clear speech found, or the clip is invalid or longer than two minutes.",
                        422,
                    )
                if response.status_code != 200:
                    fail(
                        "speech_unavailable",
                        "Speech is starting or unavailable. Please try again shortly.",
                        503,
                    )
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 24000:
                        fail("speech_response", "The speech service returned an invalid transcript.", 502)
        result = Transcript.model_validate(json.loads(data))
        if not result.text.strip():
            fail("no_speech", "No clear speech was found. Try another recording.", 422)
        result.text = result.text.strip()
        return {
            **result.model_dump(),
            "expected_language": language["expected_language"],
            "language_mismatch": bool(
                language["expected_language"] and result.language != language["expected_language"]
            ),
        }
    except (TimeoutError, httpx.HTTPError):
        fail("speech_unavailable", "Transcription timed out or is unavailable. Please try again.", 503)
    except (ValueError, ValidationError):
        fail("speech_response", "The speech service returned an invalid transcript.", 502)


def register_speech_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/agent/speech")
    @db_endpoint
    def speech_config(request: Request):
        actor = actor_for(request)
        language = language_settings(resolve_locale(actor, request=request))
        return {
            "enabled": bool(settings.SPEECH_BASE_URL),
            "model": settings.SPEECH_MODEL,
            "max_bytes": MAX_AUDIO_BYTES,
            "max_seconds": MAX_AUDIO_SECONDS,
            "language_hint": language["language_hint"],
            "expected_language": language["expected_language"],
            "forced_language": language["forced_language"],
        }

    @api.post("/api/agent/transcribe")
    @rate_limit(rps=0.05, burst=3)
    async def transcribe(request: Request):
        actor = await run_db(actor_for, request)
        locale = await run_db(resolve_locale, actor, request=request)
        identity = (actor.pk, actor.household_id, actor.role)
        result = await transcribe_audio(request.body, request.META.get("CONTENT_TYPE", ""), locale=locale)

        def recheck():
            refresh_request_session(request)
            request.user = get_user(request)
            current = actor_for(request)
            if (current.pk, current.household_id, current.role) != identity:
                fail("access_changed", "Household access changed. Please record again.", 409)

        await run_db(recheck)
        return result
