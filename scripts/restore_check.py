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


def check_objects(directory, rows):
    """Exactly the files of the manifest, each unchanged."""
    expected = {str(row["id"]): row for row in rows}
    if directory.is_symlink() or {item.name for item in directory.iterdir()} != set(expected):
        raise ValueError("The files do not match the manifest")
    for name, row in expected.items():
        item = directory / name
        if str(uuid.UUID(name)) != name or item.is_symlink() or not item.is_file():
            raise ValueError("Unsafe file in the backup")
        if item.stat().st_size != row["size"] or digest(item) != row["sha256"]:
            raise ValueError("A saved file is damaged")


def verify_backup(path):
    path = Path(path).resolve()
    manifest = json.loads((path / "manifest.json").read_text())
    # Format 1, from before version 1.0, kept all files in one archive.
    files = {1: ("database.dump", "objects.tar.gz"), 2: ("database.dump",)}.get(manifest.get("format"))
    if not files:
        raise ValueError("Unsupported backup format")
    for filename in files:
        if digest(path / filename) != manifest["sha256"][filename]:
            raise ValueError("Backup checksum mismatch")
    if manifest["format"] == 2:
        check_objects(path / "objects", manifest["objects"])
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
        if manifest["format"] == 1:
            with tarfile.open(path / "objects.tar.gz", "r:gz") as archive:
                for member in archive.getmembers():
                    if not member.isfile() or str(uuid.UUID(member.name)) != member.name:
                        raise ValueError("Unsafe file in the archive")
                    archive.extract(member, scratch, filter="data")
            check_objects(scratch, manifest["objects"])
        left_out = manifest.get("left_out", {})
        return {
            "status": "passed",
            "tables": len(manifest["row_counts"]),
            "objects": len(manifest["objects"]),
            # Said here too, because a restore will not bring these back.
            "left_out": len(left_out.get("objects", [])),
            "left_out_kinds": left_out.get("kinds", []),
            "scratch_database": db,
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        if created:
            run("dropdb", "--if-exists", "--maintenance-db=" + os.environ.get("PGDATABASE", "postgres"), db)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", help="A snapshot directory, with manifest.json in it")
    args = parser.parse_args()
    try:
        print(json.dumps(verify_backup(args.backup)))
    except Exception:
        print(json.dumps({"status": "failed", "event": "restore_check_failed"}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
