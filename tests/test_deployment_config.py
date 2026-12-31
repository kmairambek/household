"""Fail before serving an unsafe or incomplete production Telegram configuration."""

import os
import sqlite3
import subprocess
import sys

import pytest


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
