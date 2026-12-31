#!/usr/bin/env python3
"""Daily consistent database + private object backups. Requires PostgreSQL 17 client tools.

Every snapshot is a complete directory. A file that did not change is stored once and linked into each
snapshot, so twenty snapshots of a video take the room of one.
"""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("image", "video", "audio", "pdf", "text")


def run(*args, timeout=900, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, timeout=timeout, **kwargs)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def left_out_kinds():
    """Kinds of files the operator keeps elsewhere, for example BACKUP_EXCLUDE_FILES=video,audio."""
    kinds = {kind.strip() for kind in os.environ.get("BACKUP_EXCLUDE_FILES", "").split(",") if kind.strip()}
    if unknown := kinds - set(KINDS):
        raise ValueError(f"BACKUP_EXCLUDE_FILES knows {', '.join(KINDS)}, not {', '.join(sorted(unknown))}")
    return kinds


def kind_of(mime):
    return "pdf" if mime == "application/pdf" else mime.split("/")[0]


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
            files = {1: ["database.dump", "objects.tar.gz"], 2: ["database.dump"]}[manifest.get("format")]
            whole = all((path / name).is_file() and not (path / name).is_symlink() for name in files)
            if manifest["format"] == 2:
                whole = whole and (path / "objects").is_dir() and not (path / "objects").is_symlink()
            if whole and manifest.get("created_at") == path.name:
                names.append(path.name)
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            continue
    return names


class Snapshot:
    """One psql connection holds an exported snapshot for the counts and the dump."""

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
            # A stalled rollback must not leave an orphan holding an old snapshot
            # while the scheduler starts another backup attempt.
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


def earlier_copies(root):
    """The files of the newest complete snapshot, which a new one can share."""
    for name in sorted(complete_backups(root), reverse=True):
        manifest = json.loads((root / name / "manifest.json").read_text())
        if manifest["format"] == 2:
            return {
                row["id"]: (root / name / "objects" / row["id"], row["size"], row["sha256"])
                for row in manifest["objects"]
            }
    return {}


def share(row, earlier, target, today):
    """Link the copy an earlier snapshot has. False means it has to be copied again."""
    path, size, checksum = earlier.get(row["id"], (None, None, None))
    if path is None or (size, checksum) != (row["size"], row["sha256"]):
        return False
    try:
        if path.is_symlink() or path.stat().st_size != size:
            return False
        # All snapshots share one copy, so each is read again about once a month to notice a bad disk.
        if int(row["id"][:4], 16) % 30 == today % 30 and digest(path) != checksum:
            return False
        os.link(path, target)
        return True
    except OSError:
        # Some network disks have no links.
        return False


def copy(row, source, target):
    """Copy one file while checking it. False means that it is not there as its row says."""
    if source.is_symlink() or not source.is_file():
        return False
    checksum = hashlib.sha256()
    with source.open("rb") as reader, target.open("wb") as writer:
        while chunk := reader.read(1024 * 1024):
            checksum.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    os.chmod(target, 0o600)
    if target.stat().st_size == row["size"] and checksum.hexdigest() == row["sha256"]:
        return True
    target.unlink()
    return False


def deleted_since(row):
    """Whether somebody deleted this file for good after the database was read."""
    sql = f"SELECT count(*) FROM household_fileobject WHERE id = '{uuid.UUID(row['id'])}'"
    return run("psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", sql, text=True).stdout.strip() == "0"


def copy_objects(root, objects, target, rows):
    """Every referenced file, in this snapshot or by its row in a list that says why it is not."""
    target.mkdir(mode=0o700)
    leave, earlier = left_out_kinds(), earlier_copies(root)
    today = datetime.now(timezone.utc).timetuple().tm_yday
    kept, left_out, deleted = [], [], []
    for row in rows:
        row = {**row, "id": str(row["id"])}
        kind = kind_of(row.pop("mime_type"))
        if kind in leave:
            left_out.append(row)
        elif share(row, earlier, target / row["id"], today) or copy(
            row, Path(objects) / row["id"], target / row["id"]
        ):
            kept.append(row)
        elif deleted_since(row):
            deleted.append(row)
        else:
            raise RuntimeError("A referenced file is missing or has an integrity mismatch")
    sync_directory(target)
    return {
        "objects": kept,
        "left_out": {"kinds": sorted(leave), "objects": left_out},
        "deleted_meanwhile": deleted,
    }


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
                    "SELECT coalesce(json_agg(row_to_json(f)), '[]'::json) FROM (SELECT id, size, sha256, mime_type FROM household_fileobject ORDER BY id) f"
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
        # A saved row means its file is in place, so files need no lock while people keep working.
        manifest = {
            "format": 2,
            "created_at": name,
            "version": os.environ.get("HOUSEHOLD_VERSION", "local"),
            "database": os.environ.get("PGDATABASE", "household"),
            "row_counts": counts,
            **copy_objects(root, objects, temporary / "objects", object_rows),
            "sha256": {"database.dump": digest(temporary / "database.dump")},
        }
        (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        if pin:
            (temporary / "KEEP").write_text("Operator-pinned recovery checkpoint. Remove with --unpin.\n")
        for path in temporary.iterdir():
            if path.is_dir():
                continue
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
        # The list of paths changes every day, so the last copy is found by its tag. Without that, and
        # with the change time that a new link sets, restic would read every snapshot again each day.
        run(
            "restic",
            "backup",
            *paths,
            "--tag",
            "household",
            "--group-by",
            "tags",
            "--ignore-ctime",
            env=env,
            timeout=12 * 3600,
        )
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
            timeout=3 * 3600,
        )
    write_marker(root, "last-success")


def report(root, path=None):
    """Tell the app how the last attempt went. A backup counts even when this cannot be written."""
    try:
        stats = {
            "kept": len(complete_backups(root)),
            "offsite": bool(os.environ.get("BACKUP_RESTIC_REPOSITORY")),
        }
        moment = "now()"
        if path:
            # When it was finished, which can be long before this service started.
            moment = f"to_timestamp({(root / 'last-success').stat().st_mtime:.3f})"
            rows = json.loads((path / "manifest.json").read_text()).get("objects", [])
            stats |= {
                "bytes": (path / "database.dump").stat().st_size + sum(row["size"] for row in rows),
                "files": len(rows),
            }
        sql = f"""
            INSERT INTO household_workerheartbeat AS row (key, last_cycle_at, last_success_at, cycle_count,
                failure_count, reminders_created, webhook_delivered, telegram_delivered, stats, stats_at)
            VALUES ('backup', {moment}, {moment if path else "NULL"}, 1, {int(not path)},
                0, 0, 0, '{json.dumps(stats)}', now())
            ON CONFLICT (key) DO UPDATE SET last_cycle_at = excluded.last_cycle_at,
                last_success_at = coalesce(excluded.last_success_at, row.last_success_at),
                cycle_count = row.cycle_count + 1, failure_count = row.failure_count + excluded.failure_count,
                stats = row.stats || excluded.stats, stats_at = now()"""
        run("psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", sql, timeout=30)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError):
        print(json.dumps({"event": "backup_not_reported", "level": "WARNING"}), flush=True)


def installed():
    """Whether the app has created its tables. On the first start it needs a moment."""
    sql = "SELECT to_regclass('public.household_fileobject') IS NOT NULL"
    return (
        run("psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", sql, text=True, timeout=30).stdout.strip() == "t"
    )


def backup_cycle(root, objects, force=False, pin=False, tell=False):
    """One round. With `tell` the app hears about the last backup even when it is not time for a new one."""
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
        due = created or not success.exists() or success.stat().st_mtime < marker.stat().st_mtime
        if due:
            sync_offsite(root)
        if due or tell:
            report(root, path)
        if due:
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
    try:
        left_out_kinds()
    except ValueError as error:
        parser.error(str(error))
    os.umask(0o077)
    waiting, told = False, False
    while True:
        try:
            if not args.once and args.unpin is None and not installed():
                if not waiting:
                    print(json.dumps({"event": "backup_waiting", "level": "INFO"}), flush=True)
                waiting = True
                time.sleep(5)
                continue
            if args.unpin is not None:
                unpin_backup(args.root, args.unpin)
                print(json.dumps({"event": "backup_unpinned", "backup": args.unpin}), flush=True)
                return
            backup_cycle(args.root, args.objects, force=args.once, pin=args.pin, tell=not told)
            told = True
            if args.once:
                return
        except Exception as error:
            # Subprocess errors can contain connection strings; never print raw stderr.
            print(json.dumps({"event": "backup_failed", "level": "ERROR"}), flush=True)
            # Another backup that is running right now is no failure of the backups.
            if args.unpin is None and not isinstance(error, BlockingIOError):
                report(Path(args.root))
                told = False
            if args.once or args.unpin is not None:
                raise SystemExit(1) from None
        time.sleep(60)


if __name__ == "__main__":
    main()
