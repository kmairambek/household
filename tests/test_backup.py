"""Backup retention and restore validation protect against accidental data loss."""

import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location(
    "household_backup", Path(__file__).resolve().parents[1] / "scripts/backup.py"
)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
sys.modules.setdefault("backup", backup)
spec = importlib.util.spec_from_file_location(
    "household_restore", Path(__file__).resolve().parents[1] / "scripts/restore_check.py"
)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


def test_retains_daily_and_weekly_recovery_points():
    start = datetime(2026, 9, 6)
    names = [(start - timedelta(days=i)).strftime("%Y%m%dT%H%M%S%fZ") for i in range(100)]
    retained = backup.retained_names(names)
    assert set(names[:14]) <= retained
    assert len(retained) <= 22
    assert names[-1] not in retained
    assert "unrelated-directory" not in backup.retained_names(["unrelated-directory", *names])


def test_restore_refuses_corruption_before_creating_scratch_database(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"format": 1, "sha256": {"database.dump": "wrong"}}))
    (tmp_path / "database.dump").write_bytes(b"not a real dump")
    with patch.object(restore, "run") as command, pytest.raises(ValueError, match="checksum"):
        restore.verify_backup(tmp_path)
    command.assert_not_called()


def test_offsite_failure_retries_copy_without_repeated_database_dumps(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_RESTIC_REPOSITORY", "/unavailable-repository")
    monkeypatch.setenv("BACKUP_RESTIC_PASSWORD", "test-only")
    name = "20260906T172001423346Z"
    complete_fixture(tmp_path, name)
    (tmp_path / "last-local").write_text(name)
    with (
        patch.object(backup, "create_backup") as dump,
        patch.object(backup, "run", side_effect=RuntimeError("offline")),
    ):
        for _ in range(2):
            with pytest.raises(RuntimeError, match="offline"):
                backup.backup_cycle(tmp_path, tmp_path / "objects")
    dump.assert_not_called()
    assert not (tmp_path / "last-success").exists()
    assert (tmp_path / name).is_dir()


def test_failed_restore_removes_only_its_random_scratch_database(tmp_path, monkeypatch):
    monkeypatch.setenv("PGDATABASE", "live_household_do_not_delete")
    for name in ("database.dump", "objects.tar.gz"):
        (tmp_path / name).write_bytes(b"test fixture")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "format": 1,
                "sha256": {
                    name: backup.digest(tmp_path / name) for name in ("database.dump", "objects.tar.gz")
                },
            }
        )
    )
    calls = []

    def command(*args, **kwargs):
        calls.append(args)
        if args[0] == "pg_restore":
            raise RuntimeError("invalid dump")

    with patch.object(restore, "run", side_effect=command), pytest.raises(RuntimeError):
        restore.verify_backup(tmp_path)
    assert [call[0] for call in calls] == ["createdb", "pg_restore", "dropdb"]
    scratch = calls[0][-1]
    assert scratch.startswith("household_restore_") and len(scratch) == 50
    assert calls[-1][-1] == scratch
    assert scratch != "live_household_do_not_delete"


def complete_fixture(root, name):
    path = root / name
    path.mkdir()
    (path / "manifest.json").write_text(json.dumps({"format": 1, "created_at": name}))
    (path / "database.dump").write_bytes(b"dump")
    (path / "objects.tar.gz").write_bytes(b"archive")
    return path


def test_retention_candidates_exclude_incomplete_and_unrelated_directories(tmp_path):
    valid = "20260801T010203000004Z"
    complete_fixture(tmp_path, valid)
    incomplete = tmp_path / "20260906T010203000004Z"
    incomplete.mkdir()
    unrelated = tmp_path / ("x" * len(valid))
    unrelated.mkdir()
    (unrelated / "manifest.json").write_text("{}")
    wrong = complete_fixture(tmp_path, "20260802T010203000004Z")
    (wrong / "manifest.json").write_text(json.dumps({"format": 1, "created_at": valid}))
    link = tmp_path / "20260803T010203000004Z"
    link.symlink_to(tmp_path / valid)
    assert backup.complete_backups(tmp_path) == [valid]
    assert incomplete.exists() and unrelated.exists() and wrong.exists() and link.is_symlink()


@pytest.mark.parametrize("pin", [False, True])
def test_new_backup_directory_and_optional_pin_are_durable_before_retention(tmp_path, pin):
    old = complete_fixture(tmp_path, "20200101T000000000000Z")
    calls = []
    synced_inodes = set()

    def sync(path):
        path = Path(path)
        if path.name.startswith(".pending-"):
            assert (path / "KEEP").exists() is pin
            if pin:
                assert (path / "KEEP").stat().st_ino in synced_inodes
                assert (path / "KEEP").stat().st_mode & 0o777 == 0o600
        calls.append(("sync", path.name))

    class FakeSnapshot:
        id = "test-snapshot"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def query(self, sql):
            return "[]" if "json_agg" in sql else ""

    def run(*args):
        Path(next(arg.removeprefix("--file=") for arg in args if arg.startswith("--file="))).write_bytes(
            b"dump"
        )

    def remove(path):
        calls.append(("remove", Path(path).name))

    with (
        patch.object(backup, "Snapshot", FakeSnapshot),
        patch.object(backup, "run", side_effect=run),
        patch.object(backup.os, "fsync", side_effect=lambda fd: synced_inodes.add(os.fstat(fd).st_ino)),
        patch.object(backup, "sync_directory", side_effect=sync),
        patch.object(backup, "retained_names", side_effect=lambda names: set(names) - {old.name}),
        patch.object(backup.shutil, "rmtree", side_effect=remove),
    ):
        result = backup.create_backup(tmp_path, tmp_path / "objects", pin=pin)
    # The files, the snapshot that names them, and its place in the list, all before anything is deleted.
    assert calls[0] == ("sync", "objects")
    assert calls[1][0] == "sync" and calls[1][1].startswith(".pending-")
    assert calls[2] == ("sync", tmp_path.name)
    assert ("remove", old.name) in calls[3:]
    assert result.name.startswith("202")


def test_pin_preserves_same_day_rollback_and_old_checkpoint_until_explicit_unpin(tmp_path):
    start = datetime(2026, 9, 7, 12)
    names = [(start - timedelta(days=i)).strftime("%Y%m%dT%H%M%S%fZ") for i in range(100)]
    for name in names:
        complete_fixture(tmp_path, name)
    pre_upgrade = complete_fixture(tmp_path, "20260907T090000000000Z")
    discarded_same_day = complete_fixture(tmp_path, "20260907T080000000000Z")
    ancient = tmp_path / names[-1]
    for snapshot in [pre_upgrade, ancient]:
        (snapshot / "KEEP").write_text("Pinned checkpoint")
    backup.prune_backups(tmp_path)
    assert pre_upgrade.exists() and ancient.exists()
    assert not discarded_same_day.exists()
    expected = backup.retained_names(names) | {pre_upgrade.name, ancient.name}
    assert set(backup.complete_backups(tmp_path)) == expected
    for snapshot in [pre_upgrade, ancient]:
        with patch.object(backup, "sync_directory", wraps=backup.sync_directory) as sync:
            backup.unpin_backup(tmp_path, snapshot.name)
        sync.assert_called_once_with(snapshot)
        assert snapshot.exists() and not (snapshot / "KEEP").exists()
    # Unpin only permits later retention; it never removes a backup immediately.
    backup.prune_backups(tmp_path)
    assert not pre_upgrade.exists() and not ancient.exists()
    assert set(backup.complete_backups(tmp_path)) == backup.retained_names(names)


def test_unpin_rejects_paths_outside_complete_backups(tmp_path):
    snapshot = complete_fixture(tmp_path, "20260907T090000000000Z")
    marker = snapshot / "KEEP"
    marker.write_text("Pinned checkpoint")
    for name in ["../" + snapshot.name, str(snapshot), "missing", ""]:
        with pytest.raises(ValueError, match="complete backup"):
            backup.unpin_backup(tmp_path, name)
    assert marker.exists()


def test_pin_requires_explicit_once_and_scheduler_never_pins(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["backup.py", "--pin"])
    with patch.object(backup, "backup_cycle") as cycle, pytest.raises(SystemExit) as error:
        backup.main()
    assert error.value.code == 2
    cycle.assert_not_called()
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path)])
    with (
        patch.object(backup, "installed", return_value=True),
        patch.object(backup, "backup_cycle") as cycle,
        patch.object(backup.time, "sleep", side_effect=StopIteration),
        pytest.raises(StopIteration),
    ):
        backup.main()
    cycle.assert_called_once_with(str(tmp_path), "/objects", force=False, pin=False, tell=True)
    with pytest.raises(ValueError, match="one-time"):
        backup.backup_cycle(tmp_path, "/objects", pin=True)


def test_a_new_installation_is_backed_up_as_soon_as_its_tables_exist(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path)])
    with (
        patch.object(backup, "installed", side_effect=[False, False, True]),
        patch.object(backup, "backup_cycle") as cycle,
        patch.object(backup.time, "sleep", side_effect=[None, None, StopIteration]) as sleep,
        pytest.raises(StopIteration),
    ):
        backup.main()
    cycle.assert_called_once()
    assert [call.args for call in sleep.call_args_list] == [(5,), (5,), (60,)]
    printed = capsys.readouterr().out
    assert printed.count("backup_waiting") == 1 and "backup_failed" not in printed


def test_a_database_that_does_not_answer_is_a_failed_backup(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path)])
    with (
        patch.object(backup, "run", side_effect=subprocess.CalledProcessError(2, "psql")),
        patch.object(backup.time, "sleep", side_effect=StopIteration),
        pytest.raises(StopIteration),
    ):
        backup.main()
    assert "backup_failed" in capsys.readouterr().out


def test_the_app_hears_about_backups_after_a_start_and_after_a_failure(monkeypatch, tmp_path):
    name = "20260906T172001423346Z"
    complete_fixture(tmp_path, name)
    (tmp_path / "last-local").write_text(name)
    (tmp_path / "last-success").write_text("")
    finished = time.time() - 3600
    os.utime(tmp_path / "last-success", (finished, finished))
    os.utime(tmp_path / "last-local", (finished - 60, finished - 60))
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path)])
    offline = subprocess.CalledProcessError(2, "psql")
    # A start, a quiet round, a database that is away, its return, a quiet round and a busy lock.
    rounds = [True, True, offline, True, True, BlockingIOError(), True]
    with (
        patch.object(backup, "installed", side_effect=rounds),
        patch.object(backup, "create_backup") as dump,
        patch.object(backup, "report") as told,
        patch.object(backup.time, "sleep", side_effect=[None] * 6 + [StopIteration]),
        pytest.raises(StopIteration),
    ):
        backup.main()
    dump.assert_not_called()
    assert [call.args[1:] for call in told.call_args_list] == [(tmp_path / name,), (), (tmp_path / name,)]
    with patch.object(backup, "run") as command:
        backup.report(tmp_path, tmp_path / name)
        backup.report(tmp_path)
    good, bad = (call.args[-1] for call in command.call_args_list)
    # The time of the backup itself, so an old one is still seen as late.
    assert good.count(f"to_timestamp({finished:.3f})") == 2 and "now(), NULL" in bad


def test_once_pin_is_explicit_and_unpin_never_creates_a_backup(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path), "--once", "--pin"])
    with patch.object(backup, "backup_cycle") as cycle:
        backup.main()
    cycle.assert_called_once_with(str(tmp_path), "/objects", force=True, pin=True, tell=True)
    snapshot = complete_fixture(tmp_path, "20260907T090000000000Z")
    (snapshot / "KEEP").write_text("Pinned checkpoint")
    monkeypatch.setattr(sys, "argv", ["backup.py", "--root", str(tmp_path), "--unpin", snapshot.name])
    with patch.object(backup, "backup_cycle") as cycle:
        backup.main()
    cycle.assert_not_called()
    assert not (snapshot / "KEEP").exists()


def test_invalid_local_marker_cannot_report_success_without_a_new_dump(tmp_path):
    (tmp_path / "last-local").write_text("missing-or-partial-directory")
    with (
        patch.object(backup, "create_backup", side_effect=RuntimeError("database unavailable")) as dump,
        patch.object(backup, "sync_offsite") as sync,
        pytest.raises(RuntimeError),
    ):
        backup.backup_cycle(tmp_path, tmp_path / "objects")
    dump.assert_called_once()
    sync.assert_not_called()
    assert not (tmp_path / "last-success").exists()


def test_offsite_copy_selects_only_completed_snapshots(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_RESTIC_REPOSITORY", "/test-repository")
    monkeypatch.setenv("BACKUP_RESTIC_PASSWORD", "test-only")
    valid = complete_fixture(tmp_path, "20260906T010203000004Z")
    unrelated = tmp_path / "unrelated-private-directory"
    unrelated.mkdir()
    (unrelated / "manifest.json").write_text("{}")
    with patch.object(backup, "run") as command:
        backup.sync_offsite(tmp_path)
    assert command.call_args_list[0].args[:5] == ("restic", "backup", str(valid), "--tag", "household")
    # A first copy of years of videos over a home connection takes hours, not fifteen minutes.
    assert command.call_args_list[0].kwargs["timeout"] >= 6 * 3600
    assert (tmp_path / "last-success").exists()


def test_offsite_copy_includes_pinned_same_day_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_RESTIC_REPOSITORY", "/test-repository")
    monkeypatch.setenv("BACKUP_RESTIC_PASSWORD", "test-only")
    checkpoint = complete_fixture(tmp_path, "20260907T090000000000Z")
    (checkpoint / "KEEP").write_text("Pinned checkpoint")
    newest = complete_fixture(tmp_path, "20260907T120000000000Z")
    backup.prune_backups(tmp_path)
    with patch.object(backup, "run") as command:
        backup.sync_offsite(tmp_path)
    assert command.call_args_list[0].args[:6] == (
        "restic",
        "backup",
        str(checkpoint),
        str(newest),
        "--tag",
        "household",
    )


FILES = {
    "0005a000-0000-4000-8000-000000000001": (b"a photo", "image/jpeg"),
    "0005a000-0000-4000-8000-000000000002": (b"a video", "video/mp4"),
}


@pytest.fixture
def household_files(tmp_path):
    """A database with two files, answered without a database."""
    objects, root = tmp_path / "objects", tmp_path / "backups"
    objects.mkdir()
    rows = []
    for name, (content, mime) in FILES.items():
        (objects / name).write_bytes(content)
        size, checksum = len(content), backup.digest(objects / name)
        rows.append({"id": name, "size": size, "sha256": checksum, "mime_type": mime})
    remaining = {name: "1" for name in FILES}

    class FakeSnapshot:
        id = "test-snapshot"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def query(self, sql):
            return json.dumps(rows) if "json_agg" in sql else ""

    def run(*args, **kwargs):
        if args[0] == "pg_dump":
            Path(args[-1].removeprefix("--file=")).write_bytes(b"dump")
        name = next((name for name in FILES if name in args[-1]), None)
        return SimpleNamespace(stdout=remaining.get(name, "0"))

    with patch.object(backup, "Snapshot", FakeSnapshot), patch.object(backup, "run", side_effect=run):
        yield SimpleNamespace(objects=objects, root=root, rows=rows, remaining=remaining)


def test_snapshots_share_files_that_did_not_change(household_files):
    home = household_files
    photo, video = FILES
    first = backup.create_backup(home.root, home.objects, pin=True)
    second = backup.create_backup(home.root, home.objects)
    for name in FILES:
        assert (first / "objects" / name).stat().st_ino == (second / "objects" / name).stat().st_ino
        assert (second / "objects" / name).stat().st_mode & 0o777 == 0o600
    # Removing the older snapshot leaves the newer one whole.
    backup.unpin_backup(home.root, first.name)
    backup.prune_backups(home.root)
    assert not first.exists() and (second / "objects" / video).read_bytes() == b"a video"
    # A damaged live file cannot replace a good copy, and a damaged copy is never shared.
    (home.objects / photo).write_bytes(b"a ph0to")
    third = backup.create_backup(home.root, home.objects)
    assert (third / "objects" / photo).read_bytes() == b"a photo"
    (home.objects / photo).write_bytes(b"a photo")
    (third / "objects" / photo).write_bytes(b"cut")
    fourth = backup.create_backup(home.root, home.objects)
    assert (fourth / "objects" / photo).read_bytes() == b"a photo"


def test_a_shared_copy_is_read_again_once_a_month(household_files):
    home = household_files
    photo = next(iter(FILES))
    first = backup.create_backup(home.root, home.objects)
    (first / "objects" / photo).write_bytes(b"a ph0to")
    row = {key: home.rows[0][key] for key in ("id", "size", "sha256")}
    earlier = backup.earlier_copies(home.root)
    shared = [backup.share(row, earlier, home.root / f"copy-{day}", day) for day in range(30)]
    assert shared.count(False) == 1


def test_a_snapshot_says_what_it_leaves_out(household_files, monkeypatch):
    home = household_files
    photo, video = FILES
    monkeypatch.setenv("BACKUP_EXCLUDE_FILES", "video, audio")
    path = backup.create_backup(home.root, home.objects)
    manifest = json.loads((path / "manifest.json").read_text())
    assert [row["id"] for row in manifest["objects"]] == [photo]
    assert manifest["left_out"]["kinds"] == ["audio", "video"]
    assert [row["id"] for row in manifest["left_out"]["objects"]] == [video]
    monkeypatch.setenv("BACKUP_EXCLUDE_FILES", "films")
    monkeypatch.setattr(sys, "argv", ["backup.py", "--once"])
    with pytest.raises(SystemExit):
        backup.main()


def test_a_missing_file_stops_the_backup_unless_it_was_deleted_for_good(household_files):
    home = household_files
    photo, video = FILES
    (home.objects / video).unlink()
    with pytest.raises(RuntimeError, match="missing"):
        backup.create_backup(home.root, home.objects)
    assert backup.complete_backups(home.root) == [] and not list(home.root.glob(".pending-*"))
    home.remaining[video] = "0"
    path = backup.create_backup(home.root, home.objects)
    manifest = json.loads((path / "manifest.json").read_text())
    assert [row["id"] for row in manifest["deleted_meanwhile"]] == [video]


def test_restore_check_reads_every_file(household_files):
    home = household_files
    path = backup.create_backup(home.root, home.objects)
    with patch.object(restore, "run") as command:
        assert restore.verify_backup(path)["objects"] == 2
        (path / "objects" / next(iter(FILES))).write_bytes(b"a ph0to")
        command.reset_mock()
        with pytest.raises(ValueError, match="damaged"):
            restore.verify_backup(path)
        (path / "objects" / "extra").write_bytes(b"x")
        with pytest.raises(ValueError, match="manifest"):
            restore.verify_backup(path)
    command.assert_not_called()


def test_snapshot_shutdown_kills_stalled_lock_holder():
    import subprocess
    from unittest.mock import Mock

    snapshot = backup.Snapshot()
    snapshot.process = Mock()
    snapshot.process.poll.return_value = None
    snapshot.process.wait.side_effect = [subprocess.TimeoutExpired("psql", 30), 0]
    with pytest.raises(subprocess.TimeoutExpired):
        snapshot.__exit__(None, None, None)
    snapshot.process.kill.assert_called_once()
    assert snapshot.process.wait.call_count == 2
