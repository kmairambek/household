#!/usr/bin/env python3
"""Daily consistent database + private object backups. Requires PostgreSQL 17 client tools."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, timeout=900, **kwargs)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_marker(root, name, value=""):
    pending = root / ("." + name + ".pending")
    with pending.open("w") as stream:
        pending.chmod(0o600)
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(root / name)
    sync_directory(root)


def complete_backups(root):
    """Only recognized complete snapshots participate in destructive retention."""
    names = []
    for path in Path(root).iterdir():
        if path.is_symlink() or not path.is_dir() or (path / "manifest.json").is_symlink():
            continue
        try:
            stamp = datetime.strptime(path.name, "%Y%m%dT%H%M%S%fZ")
            if stamp.strftime("%Y%m%dT%H%M%S%fZ") != path.name:
                continue
            manifest = json.loads((path / "manifest.json").read_text())
            if (
                manifest.get("format") == 1
                and manifest.get("created_at") == path.name
                and all(
                    (path / name).is_file() and not (path / name).is_symlink()
                    for name in ("database.dump", "objects.tar.gz")
                )
            ):
                names.append(path.name)
        except (ValueError, OSError, TypeError, AttributeError):
            continue
    return names


class Snapshot:
    """One psql connection holds an exported snapshot and prevents attachment purge."""

    def __enter__(self):
        self.process = subprocess.Popen(
            ["psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            self.query("BEGIN ISOLATION LEVEL REPEATABLE READ")
            self.query("SET LOCAL lock_timeout = '30s'")
            self.query("SET LOCAL statement_timeout = '900s'")
            # Uploads/deletions acquire ROW EXCLUSIVE; reads and the dump remain concurrent.
            self.query("LOCK TABLE household_fileobject IN SHARE MODE")
            self.id = self.query("SELECT pg_export_snapshot()")
            return self
        except BaseException:
            self.process.kill()
            self.process.wait(timeout=10)
            raise

    def query(self, sql):
        self.process.stdin.write(sql + ";\n\\echo __household_end__\n")
        self.process.stdin.flush()
        lines = []
        for line in self.process.stdout:
            if line.rstrip("\n") == "__household_end__":
                return "\n".join(lines)
            lines.append(line.rstrip("\n"))
        raise RuntimeError("Backup snapshot connection failed")

    def __exit__(self, *_):
        try:
            if self.process.poll() is None:
                self.process.stdin.write("ROLLBACK;\n\\q\n")
                self.process.stdin.flush()
            self.process.wait(timeout=30)
        except BaseException:
            # A stalled rollback must not leave an orphan holding the file-table
            # lock while the scheduler starts another backup attempt.
            self.process.kill()
            self.process.wait(timeout=10)
            raise


def retained_names(entries):
    """Keep 14 daily and one from each of 8 most recent ISO weeks."""
    ordered = sorted(entries, reverse=True)
    daily, weekly, keep = set(), set(), set()
    for name in ordered:
        try:
            date = datetime.strptime(name, "%Y%m%dT%H%M%S%fZ")
        except ValueError:
            continue
        day, week = date.date(), date.isocalendar()[:2]
        if (day not in daily and len(daily) < 14) or (week not in weekly and len(weekly) < 8):
            keep.add(name)
        daily.add(day)
        weekly.add(week)
    return keep


def prune_backups(root):
    root = Path(root)
    names = complete_backups(root)
    # A pin is additive to normal retention. Treat any KEEP entry as a pin so
    # an unusual marker cannot accidentally destroy an operator checkpoint.
    keep = retained_names(names) | {name for name in names if os.path.lexists(root / name / "KEEP")}
    for old in names:
        if old not in keep:
            shutil.rmtree(root / old)


def create_backup(root, objects, pin=False):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    temporary, final = root / (".pending-" + name), root / name
    temporary.mkdir(mode=0o700)
    try:
        with Snapshot() as snapshot:
            tables = snapshot.query(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            ).splitlines()
            counts = {
                table: int(snapshot.query('SELECT count(*) FROM "' + table.replace('"', '""') + '"'))
                for table in tables
            }
            object_rows = json.loads(
                snapshot.query(
                    "SELECT coalesce(json_agg(row_to_json(f)), '[]'::json) FROM (SELECT id, size, sha256 FROM household_fileobject ORDER BY id) f"
                )
            )
            run(
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-acl",
                "--snapshot=" + snapshot.id,
                "--file=" + str(temporary / "database.dump"),
            )
            with tarfile.open(temporary / "objects.tar.gz", "w:gz") as archive:
                for row in object_rows:
                    source = Path(objects) / str(row["id"])
                    if (
                        source.is_symlink()
                        or not source.is_file()
                        or source.stat().st_size != row["size"]
                        or digest(source) != row["sha256"]
                    ):
                        raise RuntimeError("A referenced attachment is missing or has an integrity mismatch")
                    archive.add(source, arcname=str(row["id"]), recursive=False)
            manifest = {
                "format": 1,
                "created_at": name,
                "version": os.environ.get("HOUSEHOLD_VERSION", "local"),
                "database": os.environ.get("PGDATABASE", "household"),
                "row_counts": counts,
                "objects": object_rows,
                "sha256": {
                    filename: digest(temporary / filename) for filename in ("database.dump", "objects.tar.gz")
                },
            }
            (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        if pin:
            (temporary / "KEEP").write_text("Operator-pinned recovery checkpoint. Remove with --unpin.\n")
        for path in temporary.iterdir():
            os.chmod(path, 0o600)
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        sync_directory(temporary)
        temporary.rename(final)
        # Persist the new directory entry before deleting any older recovery point.
        sync_directory(root)
        prune_backups(root)
        write_marker(root, "last-local", name)
        return final
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def sync_offsite(root):
    repository = os.environ.get("BACKUP_RESTIC_REPOSITORY", "")
    password = os.environ.get("BACKUP_RESTIC_PASSWORD", "")
    if bool(repository) != bool(password):
        raise RuntimeError("Both restic repository and password are required")
    if repository:
        env = {
            **os.environ,
            "RESTIC_REPOSITORY": repository,
            "RESTIC_PASSWORD": password,
            "RESTIC_CACHE_DIR": "/tmp/restic-cache",
        }
        # Retry the retained local snapshots, without creating a new DB dump every minute.
        paths = sorted(str(root / name) for name in complete_backups(root))
        if not paths:
            raise RuntimeError("No complete local recovery point is available for off-host copy")
        run("restic", "backup", *paths, "--tag", "household", env=env)
        run(
            "restic",
            "forget",
            "--tag",
            "household",
            "--group-by",
            "tags",
            "--keep-daily",
            "14",
            "--keep-weekly",
            "8",
            "--prune",
            env=env,
        )
    write_marker(root, "last-success")


def backup_cycle(root, objects, force=False, pin=False):
    if pin and not force:
        raise ValueError("Pinning requires an explicit one-time backup")
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Scheduled and operator-triggered backups cannot race retention or last-success.
    with (root / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        marker = root / "last-local"
        selected = marker.read_text().strip() if marker.exists() else ""
        created = (
            force or selected not in complete_backups(root) or time.time() - marker.stat().st_mtime >= 86400
        )
        path = create_backup(root, objects, pin=pin) if created else root / selected
        success = root / "last-success"
        if created or not success.exists() or success.stat().st_mtime < marker.stat().st_mtime:
            sync_offsite(root)
            print(json.dumps({"event": "backup_complete", "backup": path.name}), flush=True)
        return path


def unpin_backup(root, name):
    root = Path(root)
    # Use the same lock as creation/retention. A canonical complete snapshot
    # name is required; user-provided paths cannot escape the backup root.
    with (root / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if name not in complete_backups(root):
            raise ValueError("Choose a complete backup directory")
        marker = root / name / "KEEP"
        marker.unlink(missing_ok=True)
        sync_directory(root / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--once", action="store_true")
    action.add_argument(
        "--unpin", metavar="BACKUP_DIRECTORY", help="Allow retention to prune this checkpoint"
    )
    parser.add_argument(
        "--pin", action="store_true", help="Preserve the new --once backup until explicitly unpinned"
    )
    parser.add_argument("--root", default="/backups")
    parser.add_argument("--objects", default="/objects")
    args = parser.parse_args()
    if args.pin and not args.once:
        parser.error("--pin requires --once")
    os.umask(0o077)
    while True:
        try:
            if args.unpin is not None:
                unpin_backup(args.root, args.unpin)
                print(json.dumps({"event": "backup_unpinned", "backup": args.unpin}), flush=True)
                return
            backup_cycle(args.root, args.objects, force=args.once, pin=args.pin)
            if args.once:
                return
        except Exception:
            # Subprocess errors can contain connection strings; never print raw stderr.
            print(json.dumps({"event": "backup_failed", "level": "ERROR"}), flush=True)
            if args.once or args.unpin is not None:
                raise SystemExit(1) from None
        time.sleep(60)


if __name__ == "__main__":
    main()
