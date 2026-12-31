"""Explicitly controllable release migration, with the privileged DB connection."""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.environment import env_bool  # noqa: E402

if env_bool("HOUSEHOLD_AUTO_MIGRATE", True):
    subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], check=True)
else:
    print("Automatic migration disabled; the operator must migrate before starting this release.")
# Enforce the runtime timeout on existing installations as well as fresh databases.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()
from django.db import connection  # noqa: E402
from django.db.migrations.executor import MigrationExecutor  # noqa: E402

if not env_bool("HOUSEHOLD_AUTO_MIGRATE", True):
    executor = MigrationExecutor(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise SystemExit(
            "Pending migrations: take a backup, then run migrate with HOUSEHOLD_AUTO_MIGRATE=true."
        )

if connection.vendor == "postgresql":
    with connection.cursor() as cursor:
        cursor.execute("ALTER ROLE household_app SET statement_timeout = '15s'")
