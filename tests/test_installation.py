"""The page for whoever runs the server: states and sizes, and nothing about a family."""

import json
import socket
import threading
from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from django.utils import timezone
from test_backup import backup, complete_fixture

from household import installation, storage
from household.models import WorkerHeartbeat


@pytest.fixture
def local(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "qwen3:8b"
    settings.AI_LOCAL_MODELS, settings.AI_SMALL_MODEL = "qwen3:8b", "tiny"


@pytest.mark.parametrize(
    ("installed", "state", "missing"),
    [
        (["qwen3:8b", "tiny:latest"], "ok", []),
        (["qwen3:8b"], "incomplete", ["tiny"]),
        ([], "incomplete", ["qwen3:8b", "tiny"]),
        (httpx.ConnectError("no"), "unavailable", []),
    ],
)
def test_models_that_are_offered_but_not_there_are_named(local, installed, state, missing):
    answer = {"side_effect": installed} if isinstance(installed, Exception) else {"return_value": installed}
    with patch.object(installation, "listed_models", **answer):
        shown = installation.models()
    assert (shown["state"], shown["missing"], shown["small"]) == (state, missing, "tiny")


def test_nothing_is_asked_when_nothing_is_set_up(settings):
    settings.AI_LOCAL_MODELS, settings.AI_SMALL_MODEL, settings.AI_MODEL = "", "", ""
    settings.SPEECH_BASE_URL, settings.ATTACHMENTS_ENABLED = "", False
    with patch.object(installation.httpx, "Client") as client, patch.object(installation.httpx, "get") as get:
        assert installation.models()["state"] == "off"
        assert installation.speech()["state"] == "off"
        assert installation.scanner() == "off"
    client.assert_not_called()
    get.assert_not_called()


@pytest.mark.parametrize(
    ("answer", "state"),
    [
        (httpx.Response(503, json={"ready": False}), "unavailable"),
        (httpx.Response(200, json={"ready": True}), "ok"),
        (httpx.Response(200, text="another service"), "unavailable"),
        (httpx.ConnectError("no"), "unavailable"),
    ],
)
def test_speech_is_ready_when_its_model_is_loaded(settings, answer, state):
    settings.SPEECH_BASE_URL = "http://speech:8091"
    with patch.object(installation.httpx, "get", side_effect=[answer]):
        assert installation.speech()["state"] == state


def test_the_antivirus_has_to_answer(settings):
    settings.ATTACHMENTS_ENABLED, settings.FILE_SCANNER = True, "off"
    assert installation.scanner() == "unchecked"
    settings.FILE_SCANNER = "clamav"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        settings.CLAMAV_HOST, settings.CLAMAV_PORT = listener.getsockname()

        def answer():
            peer, _ = listener.accept()
            with peer:
                assert peer.recv(16) == b"zPING\0"
                peer.sendall(b"PONG\0")

        thread = threading.Thread(target=answer)
        thread.start()
        assert storage.scanner_ready() and thread.join(5) is None
    assert installation.scanner() == "unavailable"


@pytest.mark.parametrize(
    ("attempt", "success", "worker", "saved"),
    [(0, 0, "ok", "ok"), (0, 1, "ok", "failed"), (30, 30, "late", "late"), (0, 30, "failed", "failed")],
)
def test_a_service_is_late_or_failing_or_fine(db, attempt, success, worker, saved):
    now = timezone.now()
    longest = timedelta(hours=26)
    times = {
        "last_cycle_at": now - timedelta(hours=attempt),
        "last_success_at": now - timedelta(hours=success),
    }
    for key in ("worker", "backup"):
        WorkerHeartbeat.objects.create(key=key, **times)
    assert installation.running("worker", longest)[0]["state"] == worker
    assert installation.running("backup", longest)[0]["state"] == saved


def test_the_overview_adds_up_and_names_nobody(owner, local):
    never = installation.running("backup", timedelta(hours=26))[0]
    assert never == {"state": "never", "last_success_at": None}
    WorkerHeartbeat.objects.create(
        key="backup",
        last_cycle_at=timezone.now(),
        last_success_at=timezone.now(),
        stats={"bytes": 5, "kept": 2},
    )
    with patch.object(installation, "listed_models", return_value=["qwen3:8b", "tiny"]):
        shown = installation.overview()
    assert shown["households"] == 1 and shown["storage"]["database_bytes"] > 0
    assert shown["backup"]["bytes"] == 5 and shown["backup"]["offsite"] is None
    text = json.dumps(shown)
    assert owner.household.name not in text and owner.user.username not in text


def test_a_backup_reports_what_it_kept_and_survives_an_old_database(tmp_path, monkeypatch, capsys):
    name = "20260906T172001423346Z"
    complete_fixture(tmp_path, name)
    manifest = json.loads((tmp_path / name / "manifest.json").read_text())
    manifest["objects"] = [{"id": "a", "size": 7, "sha256": "x"}]
    (tmp_path / name / "manifest.json").write_text(json.dumps(manifest))
    dump = (tmp_path / name / "database.dump").stat().st_size
    backup.write_marker(tmp_path, "last-success")
    with patch.object(backup, "run") as run:
        backup.report(tmp_path, tmp_path / name)
        backup.report(tmp_path)
    good, bad = [call.args[-1] for call in run.call_args_list]
    assert f'"bytes": {dump + 7}, "files": 1' in good
    assert good.count("to_timestamp(") == 2 and "1, 0," in good and "NULL" not in good
    assert "'backup', now(), NULL, 1, 1," in bad and '"bytes"' not in bad
    with patch.object(backup, "run", side_effect=backup.subprocess.CalledProcessError(1, "psql")):
        backup.report(tmp_path)
    assert "backup_not_reported" in capsys.readouterr().out
