import socket
import struct
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from test_kernel import apply, make_type, member, record

from household.attachment_models import FileObject
from household.attachments import (
    FileChange,
    download_file,
    inspect_file,
    list_files,
    scan_content,
    upload_file,
)
from household.kernel import KernelError, describe, undo
from household.models import Household, Resource
from household_sdk.contracts import UndoRequest


@pytest.fixture
def storage(tmp_path):
    with (
        override_settings(
            ATTACHMENTS_ENABLED=True, ATTACHMENT_ROOT=str(tmp_path), CLAMAV_HOST="scanner", CLAMAV_PORT=3310
        ),
        patch("household.attachments.scan_content") as scanner,
    ):
        yield tmp_path, scanner


def input(version=1, key="upload-test-key"):
    return FileChange(expected_version=version, idempotency_key=key)


def test_upload_download_archive_undo_and_replay(owner, storage):
    path, scan = storage
    apply(owner, [make_type(), record()])
    first = upload_file(owner, "first", b"hello", "note.txt", input())
    key = first["attachment"]["key"]
    assert scan.call_count == 1
    assert first["change"]["version"] == 2
    assert upload_file(owner, "first", b"hello", "note.txt", input()) == first
    assert scan.call_count == 1
    assert FileObject.objects.count() == 1
    assert len(list(path.iterdir())) == 1
    assert list_files(owner, "first")["items"][0]["filename"] == "note.txt"
    assert download_file(owner, key).content == b"hello"
    assert all(r["kind"] != "attachment" for r in describe(owner)["resources"])
    assert all(r["kind"] != "attachment" for r in describe(owner, cloud=True)["resources"])
    archived = apply(owner, [{"op": "files.archive", "key": key}])
    assert list_files(owner, "first")["items"] == []
    with pytest.raises(KernelError):
        download_file(owner, key)
    undo(owner, archived["id"], UndoRequest(expected_version=3, idempotency_key="restore-test-key"))
    assert download_file(owner, key).content == b"hello"
    assert len(list(path.iterdir())) == 1


def test_attachment_permissions_inherit_parent_and_membership(owner, another_home, storage):
    apply(owner, [make_type(), record(visibility="private")])
    key = upload_file(owner, "first", b"private", "private.txt", input())["attachment"]["key"]
    for actor in [another_home, member(owner, "adult"), member(owner, "viewer")]:
        with pytest.raises(KernelError):
            download_file(actor, key)
        with pytest.raises(KernelError):
            upload_file(actor, "first", b"no", "no.txt", input(2, "denied-upload"))
    apply(owner, [{"op": "records.archive", "key": "first"}])
    with pytest.raises(KernelError):
        download_file(owner, key)
    owner.is_active = False
    owner.save()
    with pytest.raises(KernelError):
        list_files(owner, "first")


def test_member_can_attach_to_writable_record_but_viewer_cannot(owner, storage):
    apply(owner, [make_type(), record()])
    child = member(owner)
    key = upload_file(child, "first", b"child", "child.txt", input())["attachment"]["key"]
    assert download_file(owner, key).content == b"child"
    viewer = member(owner, "viewer")
    assert download_file(viewer, key).content == b"child"
    with pytest.raises(KernelError):
        apply(viewer, [{"op": "files.archive", "key": key}])


def test_refused_and_failed_upload_remove_new_objects(owner, storage):
    path, _ = storage
    apply(owner, [make_type(), record()])
    with pytest.raises(KernelError) as error:
        upload_file(owner, "first", b"hello", "hello.txt", input(9))
    assert error.value.code == "version_unknown"
    assert list(path.iterdir()) == []
    assert FileObject.objects.count() == 0
    assert Household.objects.get(pk=owner.household_id).version == 1


def test_reused_upload_key_rejects_different_content(owner, storage):
    apply(owner, [make_type(), record()])
    upload_file(owner, "first", b"one", "same.txt", input())
    with pytest.raises(KernelError) as error:
        upload_file(owner, "first", b"two", "same.txt", input())
    assert error.value.code == "idempotency_conflict"
    assert FileObject.objects.count() == 1


def test_unscanned_file_ids_and_quota_are_rejected(owner, storage):
    import uuid

    apply(owner, [make_type(), record()])
    with pytest.raises(KernelError):
        apply(owner, [{"op": "files.attach", "key": "invented", "upload_id": str(uuid.uuid4())}])
    with patch("household.attachments.QUOTA_BYTES", 3), pytest.raises(KernelError) as error:
        upload_file(owner, "first", b"four", "four.txt", input())
    assert error.value.code == "file_quota"
    assert Resource.objects.filter(kind="attachment").count() == 0


@pytest.mark.parametrize(
    "content,name",
    [
        (b"x", "../x.txt"),
        (b"x", "x%0A.txt"),
        (b"<svg/>", "x.svg"),
        (b"fake", "x.png"),
        (b"\x00", "x.txt"),
        (b"", "x.txt"),
        (b"x" * (5 * 1024 * 1024 + 1), "x.txt"),
    ],
)
def test_upload_validation(content, name):
    with pytest.raises(KernelError):
        inspect_file(content, name)


@pytest.mark.parametrize(
    "reply,code",
    [
        (b"stream: Eicar-Test-Signature FOUND\0", "file_unsafe"),
        (b"stream: scan failed ERROR\0", "file_scanner_unavailable"),
    ],
)
def test_scanner_fails_closed(reply, code):
    sock = MagicMock()
    sock.__enter__.return_value = sock
    sock.recv.return_value = reply
    with (
        override_settings(CLAMAV_HOST="scanner", CLAMAV_PORT=3310),
        patch("socket.create_connection", return_value=sock),
        pytest.raises(KernelError) as error,
    ):
        scan_content(b"test")
    assert error.value.code == code


def test_scanner_streams_content_and_accepts_only_explicit_ok():
    sock = MagicMock()
    sock.__enter__.return_value = sock
    sock.recv.return_value = b"stream: OK\0"
    with (
        override_settings(CLAMAV_HOST="scanner", CLAMAV_PORT=3310),
        patch("socket.create_connection", return_value=sock),
    ):
        scan_content(b"test")
    sock.sendall.assert_any_call(struct.pack("!I", 4) + b"test")
    with (
        override_settings(CLAMAV_HOST="scanner", CLAMAV_PORT=3310),
        patch("socket.create_connection", side_effect=socket.timeout()),
        pytest.raises(KernelError) as error,
    ):
        scan_content(b"test")
    assert error.value.code == "file_scanner_unavailable"


def test_crashed_upload_orphan_is_reconciled_on_retry(owner, storage):
    import uuid

    from household.attachments import NAMESPACE

    path, _ = storage
    apply(owner, [make_type(), record()])
    file_id = uuid.uuid5(NAMESPACE, f"{owner.household_id}:{owner.pk}:upload-test-key")
    (path / str(file_id)).write_bytes(b"interrupted partial file")
    result = upload_file(owner, "first", b"complete", "complete.txt", input())
    assert download_file(owner, result["attachment"]["key"]).content == b"complete"
    assert FileObject.objects.count() == 1
    assert len(list(path.iterdir())) == 1


def test_cleanup_preserves_committed_file_or_unavailable_database(owner, storage):
    from household.attachments import cleanup_uncommitted

    path, _ = storage
    apply(owner, [make_type(), record()])
    result = upload_file(owner, "first", b"committed", "committed.txt", input())
    file = FileObject.objects.get()
    stored = path / str(file.id)
    cleanup_uncommitted(owner, file.id, stored)
    assert stored.read_bytes() == b"committed"
    with patch(
        "household.attachments.transaction_actor", side_effect=ConnectionError("commit acknowledgement lost")
    ):
        cleanup_uncommitted(owner, file.id, stored)
    assert download_file(owner, result["attachment"]["key"]).content == b"committed"


def test_restore_cannot_bypass_record_attachment_limit(owner, storage):
    apply(owner, [make_type(), record()])
    first = upload_file(owner, "first", b"first", "first.txt", input())
    first_key = first["attachment"]["key"]
    apply(owner, [{"op": "files.archive", "key": first_key}])
    # Fixtures represent twenty other previously scanned, active attachments.
    template = Resource.objects.get(kind="attachment", key=first_key)
    for index in range(20):
        Resource.objects.create(
            household_id=owner.household_id,
            owner=owner,
            kind="attachment",
            key=f"fixture_{index}",
            body=template.body,
        )
    with pytest.raises(KernelError) as error:
        apply(owner, [{"op": "files.restore", "key": first_key}])
    assert error.value.code == "file_limit"
    assert Resource.objects.get(pk=template.pk).archived is True
