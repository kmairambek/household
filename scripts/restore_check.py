#!/usr/bin/env python3
"""Verify a backup by restoring to a uniquely named scratch DB; never overwrite a live DB."""

import argparse
import json
import os
import shutil
import tarfile
import tempfile
import uuid
from pathlib import Path

from backup import digest, run


def verify_backup(path):
    path = Path(path).resolve()
    manifest = json.loads((path / "manifest.json").read_text())
    if manifest.get("format") != 1:
        raise ValueError("Unsupported backup format")
    for filename in ("database.dump", "objects.tar.gz"):
        if digest(path / filename) != manifest["sha256"][filename]:
            raise ValueError("Backup checksum mismatch")
    db = "household_restore_" + uuid.uuid4().hex
    scratch = Path(tempfile.mkdtemp(prefix="household-restore-"))
    created = False
    try:
        run("createdb", "--maintenance-db=" + os.environ.get("PGDATABASE", "postgres"), db)
        created = True
        run(
            "pg_restore",
            "--exit-on-error",
            "--no-owner",
            "--no-acl",
            "--dbname=" + db,
            str(path / "database.dump"),
        )
        for table, expected in manifest["row_counts"].items():
            sql = 'SELECT count(*) FROM "' + table.replace('"', '""') + '"'
            actual = int(run("psql", "-XqAt", "--dbname=" + db, "-c", sql, text=True).stdout.strip())
            if actual != expected:
                raise ValueError("Restored row count differs from snapshot")
        with tarfile.open(path / "objects.tar.gz", "r:gz") as archive:
            expected_objects = {str(row["id"]): row for row in manifest["objects"]}
            members = archive.getmembers()
            if {m.name for m in members} != set(expected_objects) or len(members) != len(expected_objects):
                raise ValueError("Attachment archive does not match manifest")
            for member in members:
                if not member.isfile() or str(uuid.UUID(member.name)) != member.name:
                    raise ValueError("Unsafe attachment archive member")
                archive.extract(member, scratch, filter="data")
        for row in manifest["objects"]:
            item = scratch / str(row["id"])
            if item.stat().st_size != row["size"] or digest(item) != row["sha256"]:
                raise ValueError("Restored attachment integrity mismatch")
        return {
            "status": "passed",
            "tables": len(manifest["row_counts"]),
            "objects": len(manifest["objects"]),
            "scratch_database": db,
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        if created:
            run("dropdb", "--if-exists", "--maintenance-db=" + os.environ.get("PGDATABASE", "postgres"), db)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", help="Directory containing manifest.json, database.dump and objects.tar.gz")
    args = parser.parse_args()
    try:
        print(json.dumps(verify_backup(args.backup)))
    except Exception:
        print(json.dumps({"status": "failed", "event": "restore_check_failed"}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
