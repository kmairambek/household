"""Fail before serving an unsafe or incomplete production Telegram configuration."""

import importlib.util
import os
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def check_config(**overrides):
    env = {
        **os.environ,
        "DJANGO_SECRET_KEY": "fixture-only-deploy-secret-0123456789abcdefghijklmnopqrstuvwxyz",
        "DJANGO_DEBUG": "false",
        "DATABASE_URL": "postgresql://fixture:fixture@127.0.0.1:5432/unused",
        "TELEGRAM_MODE": "webhook",
        "TELEGRAM_BOT_TOKEN": "123456789:" + "x" * 40,
        "TELEGRAM_BOT_USERNAME": "household_fixture_bot",
        "TELEGRAM_WEBHOOK_SECRET": "test-only-webhook-secret-" + "x" * 32,
        "SITE_ADDRESS": "https://family.example.com",
        **overrides,
    }
    # Settings import validates configuration; it never connects to DB or Telegram.
    return subprocess.run(
        [sys.executable, "-c", "import config.settings"], env=env, capture_output=True, text=True
    )


def test_complete_telegram_config_imports_without_network():
    assert check_config().returncode == 0


@pytest.mark.parametrize(
    "override",
    [
        {"DJANGO_DEBUG": "true"},
        {"SITE_ADDRESS": "http://family.example.com"},
        {"SITE_ADDRESS": "https://localhost"},
        {"SITE_ADDRESS": "https://family.example.com/wrong-path"},
        {"SITE_ADDRESS": "https://user:password@family.example.com"},
        {"TELEGRAM_BOT_TOKEN": "bad-token"},
        {"TELEGRAM_BOT_USERNAME": ""},
        {"TELEGRAM_WEBHOOK_SECRET": "short"},
        {"TELEGRAM_FRAME_ANCESTORS": "*"},
        {"METRICS_ALLOWED_CIDRS": "bad-network"},
    ],
)
def test_invalid_production_configuration_fails_closed(override):
    result = check_config(**override)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert ("123456789:" + "x" * 40) not in result.stderr


def test_controlled_migration_refuses_pending_schema_and_accepts_migrated_release(tmp_path):
    database = tmp_path / "migration-check.sqlite3"
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.testing",
        "DATABASE_URL": "sqlite:///" + str(database),
        "TELEGRAM_MODE": "off",
        "HOUSEHOLD_AUTO_MIGRATE": "false",
    }

    def migrate():
        return subprocess.run(
            [sys.executable, "deploy/migrate.py"], env=env, capture_output=True, text=True, timeout=30
        )

    result = migrate()
    assert result.returncode != 0 and "Pending migrations" in result.stderr
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    env["HOUSEHOLD_AUTO_MIGRATE"] = "true"
    result = migrate()
    assert result.returncode == 0, result.stderr
    env["HOUSEHOLD_AUTO_MIGRATE"] = "false"
    result = migrate()
    assert result.returncode == 0, result.stderr


def test_the_audit_exception_stays_true():
    """The one ignored advisory is about ImageMath. Whoever starts using it must drop the exception."""
    audit = (ROOT / ".github/workflows/ci.yml").read_text()
    assert audit.count("--ignore-vuln") == 1 and "CVE-2026-137940" in audit
    code = [*ROOT.glob("household/**/*.py"), *ROOT.glob("scripts/*.py"), *ROOT.glob("speech/*.py")]
    assert not [str(path) for path in code if "ImageMath" in path.read_text()]


def configure(path, *arguments):
    spec = importlib.util.spec_from_file_location("household_configure", ROOT / "scripts/configure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main(list(arguments), path)
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


@pytest.mark.parametrize("arguments", [["--host", "Family.Example.com"], ["--small"], ["--local"]])
def test_a_generated_configuration_starts_and_keeps_its_secrets(tmp_path, capsys, arguments):
    path = tmp_path / ".env"
    values = configure(path, *arguments)
    assert path.stat().st_mode & 0o777 == 0o600
    printed = capsys.readouterr().out
    private = [values[name] for name in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "APP_DB_PASSWORD")]
    assert len(set(private)) == 3 and not [value for value in private if value in printed]
    result = check_config(**values)
    assert result.returncode == 0, result.stderr
    with pytest.raises(SystemExit, match="kept it unchanged"):
        configure(path, *arguments)


def test_a_server_is_closed_to_strangers_and_uses_the_released_images(tmp_path):
    full = configure(tmp_path / "full", "--host", "family.example.com")
    small = configure(tmp_path / "small", "--small")
    release = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    for values in (full, small):
        assert values["HOUSEHOLD_REGISTRATION"] == "false" and values["DJANGO_DEBUG"] == "false"
        assert values["HOUSEHOLD_VERSION"] == release and values["HOUSEHOLD_IMAGE_PREFIX"].startswith(
            "ghcr.io/"
        )
        assert "production" in values["COMPOSE_PROFILES"]  # daily backups
    assert full["CSRF_TRUSTED_ORIGINS"] == full["WEBAUTHN_ORIGINS"] == "https://family.example.com"
    assert (full["BIND_ADDRESS"], full["HTTPS_PORT"], full["FILE_SCANNER"]) == ("0.0.0.0", "443", "clamav")
    assert (small["BIND_ADDRESS"], small["FILE_SCANNER"], small["SPEECH_BASE_URL"]) == (
        "127.0.0.1",
        "off",
        "",
    )
    known = (ROOT / ".env.example").read_text()
    assert not [name for name in {**full, **small} if f"{name}=" not in known]


@pytest.mark.parametrize("name", ["https://family.example.com", "family", "family.example.com/", "1.2.3.4"])
def test_only_a_name_is_accepted_as_host(tmp_path, name):
    with pytest.raises(SystemExit):
        configure(tmp_path / ".env", "--host", name)
