import asyncio
import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from django_bolt import Response
from test_http import create, post
from test_http import server as app_server

from config.logging import JSONFormatter
from household import observability as obs
from household.api import APIBoundary
from household.kernel import KernelError
from household.models import AgentTurn, WorkerHeartbeat


@pytest.fixture(scope="module")
def server(request, tmp_path_factory):
    yield from app_server.__wrapped__(request, tmp_path_factory)


def test_formatter_discards_messages_arguments_exceptions_and_extra_values():
    record = logging.LogRecord(
        "httpx",
        logging.ERROR,
        __file__,
        42,
        "password=%s",
        ("secret-token",),
        (ValueError, ValueError("private record"), None),
    )
    record.safe_fields = {
        "method": "POST",
        "path": "/api/agent/turn",
        "password": "secret-password",
        "source": "api",
    }
    record.authorization = "Bearer private"
    output = JSONFormatter().format(record)
    assert all(value not in output for value in ("secret", "private record", "Bearer", "authorization"))
    assert json.loads(output)["event"] == "external_log"


def test_sentry_scrubber_drops_every_payload_channel_and_stack_locals():
    event = {
        "event_id": uuid4().hex,
        "timestamp": 1234.5,
        "request": {
            "headers": {
                "Authorization": "sensitive",
                "Cookie": "sensitive",
                "X-Telegram-Init-Data": "sensitive",
            },
            "data": {"message": "sensitive"},
        },
        "extra": {"token": "sensitive", "nested": {"init_data": "sensitive"}},
        "breadcrumbs": [{"message": "sensitive"}],
        "tags": {"password": "sensitive", "source": "api"},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "sensitive",
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "/home/private-username/app.py",
                                "function": "handler",
                                "lineno": 12,
                                "vars": {"password": "sensitive"},
                                "pre_context": ["sensitive"],
                            }
                        ]
                    },
                }
            ]
        },
    }
    output = obs.scrub_sentry_event(event)
    encoded = json.dumps(output)
    assert "sensitive" not in encoded and "private-username" not in encoded
    assert output["exception"]["values"][0]["stacktrace"]["frames"] == [
        {"filename": "app.py", "function": "handler", "lineno": 12}
    ]
    assert output["tags"] == {"source": "api"}
    assert obs.scrub_sentry_event({"timestamp": {"token": "secret"}}).get("timestamp") is None


def test_optional_tracker_is_not_imported_without_dsn(settings):
    settings.SENTRY_DSN = ""
    with patch.dict(sys.modules, {"sentry_sdk": None}):
        obs.initialize_sentry()
        obs.capture_error(ValueError("do-not-log"))


def test_tracker_disables_automatic_collection(settings, monkeypatch):
    settings.SENTRY_DSN = "https://public@example.invalid/1"
    tracker = SimpleNamespace(init=Mock(), capture_event=Mock())
    monkeypatch.setattr(obs, "_SENTRY_INITIALIZED", False)
    with patch.dict(sys.modules, {"sentry_sdk": tracker}):
        obs.capture_error(ValueError("never-expose-this"))
    options = tracker.init.call_args.kwargs
    assert options["default_integrations"] is False
    assert options["include_local_variables"] is False
    assert options["send_default_pii"] is False
    assert options["max_request_body_size"] == "never"
    assert "never-expose-this" not in json.dumps(tracker.capture_event.call_args.args[0])


def test_boundary_returns_safe_error_request_id_and_resets_context():
    request = SimpleNamespace(
        method="POST",
        path="/api/agent/turn",
        body=b'{"message":"private"}',
        META={"HTTP_X_REQUEST_ID": "password-secret"},
    )

    async def broken(_):
        raise ValueError("private exception payload")

    with patch.object(obs.LOGGER, "log") as logger:
        response = asyncio.run(APIBoundary(broken)(request))
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] != "password-secret"
    assert obs.CONTEXT.get() is None
    assert "private" not in str(logger.call_args_list)


def test_request_context_tracks_actor_across_async_database_boundary():
    from household.db import run_db

    actor = SimpleNamespace(pk=77, household_id=uuid4())
    request = SimpleNamespace(method="GET", path="/api/state", body=b"", META={})

    async def success(_):
        await run_db(obs.bind_actor, actor)
        return Response(content="ok")

    with patch.object(obs.LOGGER, "log") as logger:
        asyncio.run(APIBoundary(success)(request))
    fields = logger.call_args.kwargs["extra"]["safe_fields"]
    assert fields["household"] == str(actor.household_id) and fields["member"] == 77


def test_heartbeat_and_metrics_are_durable_aggregate_only(owner, settings, tmp_path):
    settings.WORKER_HEARTBEAT_PATH = str(tmp_path / "heartbeat")
    AgentTurn.objects.create(
        household=owner.household,
        actor=owner,
        key="metrics-private-turn",
        request_hash="x" * 64,
        status="completed",
        result={"message": "never-export-this"},
    )
    obs.touch_worker_heartbeat(reminders=2, webhooks=1, snapshot=True)
    obs.touch_worker_heartbeat(failed=True)
    row = WorkerHeartbeat.objects.get(pk="worker")
    assert row.cycle_count == 2 and row.failure_count == 1
    assert row.reminders_created == 2 and row.stats["turn"]["completed"] == 1
    assert (tmp_path / "heartbeat").exists()
    output = obs.metrics_text()
    assert 'household_agent_turns{kind="turn",status="completed"} 1' in output
    assert "household_reminders_created_total 2" in output
    assert "never-export-this" not in output and str(owner.household_id) not in output


def test_metrics_allowlist_ignores_forwarded_headers(settings):
    settings.METRICS_ALLOWED_CIDRS = ["127.0.0.0/8"]
    request = SimpleNamespace(
        META={
            "REMOTE_ADDR": "198.51.100.20",
            "HTTP_X_REAL_IP": "127.0.0.1",
            "HTTP_X_FORWARDED_FOR": "127.0.0.1",
        }
    )
    assert obs.internal_metrics_allowed(request) is False


def test_worker_survives_failure_and_records_failed_cycle(monkeypatch):
    from household.management.commands import run_worker

    monkeypatch.setattr(
        run_worker, "run_due", Mock(side_effect=KernelError("unavailable", "secret-message", 503))
    )
    heartbeat = Mock()
    monkeypatch.setattr(run_worker, "close_old_connections", Mock())
    monkeypatch.setattr(run_worker, "touch_worker_heartbeat", heartbeat)
    with patch.object(obs.LOGGER, "log") as logger:
        assert run_worker.worker_cycle(0) is False
    assert heartbeat.call_args.kwargs["failed"] is True
    assert "secret-message" not in str(logger.call_args_list)


def test_real_http_request_id_and_route_metrics(server):
    import httpx

    with httpx.Client(base_url=server) as client:
        request_id = str(uuid4())
        response = client.get("/api/health", headers={"X-Request-ID": request_id})
        assert response.headers["X-Request-ID"] == request_id
        create(client, "metrics-owner")
        response = post(client, "/api/query", {"type_key": "sensitive_title"})
        assert response.status_code == 404
        metrics = client.get("/api/metrics")
        assert metrics.status_code == 200, metrics.text
        assert 'route="/api/health",status="200"' in metrics.text
        assert 'route="/api/query",status="404"' in metrics.text
        assert "sensitive_title" not in metrics.text and "metrics-owner" not in metrics.text
        assert "household_worker_last_cycle_age_seconds -1" in metrics.text


def test_worker_once_reports_failed_cycle_to_operator():
    from django.core.management.base import CommandError

    from household.management.commands.run_worker import Command

    with (
        patch("household.management.commands.run_worker.worker_cycle", return_value=False),
        pytest.raises(CommandError, match="Worker cycle failed"),
    ):
        Command().handle(once=True)


def test_real_sentry_sdk_transport_receives_only_scrubbed_event(settings, monkeypatch):
    import sentry_sdk
    from sentry_sdk.transport import Transport

    envelopes = []

    class MemoryTransport(Transport):
        def capture_envelope(self, envelope):
            envelopes.append(envelope)

    settings.SENTRY_DSN = "https://public@example.invalid/1"
    previous = sentry_sdk.get_client()
    original_init = sentry_sdk.init
    monkeypatch.setattr(obs, "_SENTRY_INITIALIZED", False)
    monkeypatch.setattr(
        sentry_sdk, "init", lambda **options: original_init(transport=MemoryTransport(), **options)
    )
    try:
        obs.capture_error(ValueError("secret-real-sdk-value"))
        assert len(envelopes) == 1
        event = envelopes[0].get_event()
        assert event["exception"]["values"][0]["value"] == "Unhandled application error"
        assert "secret-real-sdk-value" not in json.dumps(event)
        assert not {"request", "user", "contexts", "extra", "breadcrumbs", "server_name"}.intersection(event)
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(previous)


def test_metrics_proxy_requests_are_denied_even_for_normalized_aliases(server):
    import httpx

    with httpx.Client(base_url=server, follow_redirects=False) as client:
        assert client.get("/api/metrics").status_code == 200
        for path in ("/api/metrics", "/api/metrics/", "/api//metrics", "/api/metrics;"):
            response = client.get(
                path, headers={"X-Real-IP": "198.51.100.20", "X-Forwarded-For": "198.51.100.20"}
            )
            assert "household_worker_last_cycle_age_seconds" not in response.text


def test_internal_scrape_allows_https_hint_but_rejects_proxy_identity_headers(settings):
    settings.METRICS_ALLOWED_CIDRS = ["127.0.0.0/8"]
    direct = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_PROTO": "https"}
    assert obs.internal_metrics_allowed(SimpleNamespace(META=direct))
    for key in ("HTTP_X_REAL_IP", "HTTP_X_FORWARDED_FOR"):
        assert not obs.internal_metrics_allowed(SimpleNamespace(META={**direct, key: ""}))
