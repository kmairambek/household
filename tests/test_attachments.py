"""Files: arriving in parts, checked, placed in an entry, seen only by those who may see it."""

import io
import socket
import struct
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from test_kernel import apply, member, record

from household import storage as disk
from household.agent import with_names
from household.attachment_models import FileObject, FileUpload
from household.attachments import (
    PART_BYTES,
    EmptyInput,
    UploadInput,
    asked_range,
    cancel_upload,
    empty_removed,
    finish_upload,
    list_files,
    purge_files,
    receive_part,
    show_file,
    space,
    start_upload,
)
from household.data_tools import ImportInput, export_rows, import_rows, search_rows
from household.kernel import KernelError, describe, query_rows, serialize, undo
from household.models import Household, Resource
from household.storage import inspect_file, scan
from household_sdk.contracts import Query, UndoRequest

PHOTO = Path(__file__).with_name("files") / "photo.heic"
VIDEO = bytes.fromhex("000000186674797069736f6d0000020069736f6d69736f32")
TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}


@pytest.fixture
def storage(tmp_path):
    with (
        override_settings(ATTACHMENTS_ENABLED=True, ATTACHMENT_ROOT=str(tmp_path)),
        patch("household.storage.scan", return_value=True) as scanner,
    ):
        yield tmp_path, scanner


def version(actor):
    return Household.objects.get(pk=actor.household_id).version


def upload(actor, content, name, record_key=None, key=None):
    """A complete upload, the way the app sends it."""
    data = {"filename": name, "size": len(content), "idempotency_key": key or uuid.uuid4().hex}
    begun = start_upload(actor, UploadInput(record_key=record_key, **data))
    received = begun.get("received", len(content))
    while received < len(content):
        part = content[received : received + PART_BYTES]
        received = receive_part(actor, begun["id"], received, part)["received"]
    return finish_upload(actor, begun["id"])


def attach(actor, content, name, record_key="first", key=None):
    done = upload(actor, content, name, record_key, key)
    apply(actor, [{"op": "files.attach", "key": done["file"]["key"], "upload_id": done["id"]}])
    return done["file"]["key"]


def refused(function, *args, **kwargs):
    with pytest.raises(KernelError) as error:
        function(*args, **kwargs)
    return error.value.code


def open_file(actor, key, variant="download", **headers):
    return show_file(actor, key, variant, SimpleNamespace(META=headers))


def content_of(response):
    path = getattr(response, "path", None)
    return Path(path).read_bytes() if path else response.content


def make_type(*fields, key="note", **definition):
    body = {"label": "Note", "plural": "Notes", "title_field": "title", "fields": [TITLE, *fields]}
    return {"op": "schema.put_type", "key": key, "definition": {**body, **definition}}


def file_field(key="photos", **more):
    return {"key": key, "label": key.title(), "kind": "file", **more}


# Files beside an entry


def test_add_open_archive_and_undo(owner, storage):
    path, scanner = storage
    apply(owner, [make_type(), record()])
    done = upload(owner, b"hello", "note.txt", "first", "upload-test-key")
    assert upload(owner, b"hello", "note.txt", "first", "upload-test-key") == done
    assert scanner.call_count == 1 and FileObject.objects.count() == 1
    assert not list((path / "incoming").iterdir())
    key = done["file"]["key"]
    assert list_files(owner, "first")["items"] == []
    apply(owner, [{"op": "files.attach", "key": key, "upload_id": done["id"]}])
    assert list_files(owner, "first")["items"][0]["filename"] == "note.txt"
    assert content_of(open_file(owner, key)) == b"hello"
    for cloud in (False, True):
        assert all(r["kind"] != "attachment" for r in describe(owner, cloud=cloud)["resources"])
    archived = apply(owner, [{"op": "files.archive", "key": key}])
    assert list_files(owner, "first")["items"] == []
    assert refused(open_file, owner, key) == "not_found"
    undo(owner, archived["id"], UndoRequest(expected_version=3, idempotency_key="restore-test-key"))
    assert content_of(open_file(owner, key)) == b"hello"


def test_permissions_come_from_the_entry_and_the_membership(owner, another_home, storage):
    apply(owner, [make_type(), record(visibility="private")])
    key = attach(owner, b"private", "private.txt")
    for actor in [another_home, member(owner, "adult"), member(owner, "viewer")]:
        assert refused(open_file, actor, key) in ("not_found", "file_unavailable")
        assert refused(upload, actor, b"no", "no.txt", "first") in ("not_found", "forbidden")
    apply(owner, [{"op": "records.archive", "key": "first"}])
    assert refused(open_file, owner, key) == "not_found"
    owner.is_active = False
    owner.save()
    assert refused(list_files, owner, "first") == "unauthorized"


def test_a_child_can_add_a_file_and_a_viewer_can_only_look(owner, storage):
    apply(owner, [make_type(policy={"read": "household", "write": "household"}), record()])
    key = attach(member(owner), b"child", "child.txt")
    viewer = member(owner, "viewer")
    assert content_of(open_file(viewer, key)) == b"child"
    assert refused(upload, viewer, b"x", "x.txt") == "forbidden"
    assert refused(apply, viewer, [{"op": "files.archive", "key": key}]) == "forbidden"


def test_a_file_left_out_of_a_restored_backup_says_so(owner, storage):
    apply(owner, [make_type(), record()])
    key = attach(owner, b"kept elsewhere", "notes.txt")
    disk.object_path(FileObject.objects.get().id).unlink()
    for variant in ("view", "download"):
        assert refused(open_file, owner, key, variant) == "file_unavailable"


def test_a_file_is_attached_only_by_the_person_who_added_it(owner, storage):
    apply(owner, [make_type(), record()])
    done = upload(owner, b"mine", "mine.txt", "first")
    op = {"op": "files.attach", "key": done["file"]["key"], "upload_id": done["id"]}
    assert refused(apply, member(owner, "adult"), [op]) == "file_unavailable"
    assert refused(apply, owner, [{**op, "upload_id": str(uuid.uuid4())}]) == "file_unavailable"
    FileObject.objects.update(created_at=timezone.now() - timedelta(days=2))
    assert refused(apply, owner, [op]) == "file_unavailable"


def test_an_entry_holds_twenty_files(owner, storage):
    apply(owner, [make_type(), record()])
    key = attach(owner, b"first", "first.txt")
    apply(owner, [{"op": "files.archive", "key": key}])
    template = Resource.objects.get(kind="attachment", key=key)
    for index in range(20):
        Resource.objects.create(
            household_id=owner.household_id,
            owner=owner,
            kind="attachment",
            key=f"fixture_{index}",
            body=template.body,
        )
    assert refused(apply, owner, [{"op": "files.restore", "key": key}]) == "file_limit"


# Arriving in parts


def test_an_interrupted_upload_continues_where_it_stopped(owner, storage):
    path, _ = storage
    content = VIDEO + bytes(range(256)) * 45_000
    data = UploadInput(filename="trip.mp4", size=len(content), idempotency_key="phone-upload")
    pk = start_upload(owner, data)["id"]
    receive_part(owner, pk, 0, content[:PART_BYTES])
    assert refused(finish_upload, owner, pk) == "upload_offset"
    # The phone lost the answer, so it asks again and sends the same part again.
    assert start_upload(owner, data)["received"] == PART_BYTES
    with pytest.raises(KernelError) as error:
        receive_part(owner, pk, 0, content[:PART_BYTES])
    assert (error.value.code, error.value.params) == ("upload_offset", {"received": PART_BYTES})
    receive_part(owner, pk, PART_BYTES, content[PART_BYTES : 2 * PART_BYTES])
    receive_part(owner, pk, 2 * PART_BYTES, content[2 * PART_BYTES :])
    assert refused(receive_part, owner, pk, len(content), b"more") == "file_size"
    done = finish_upload(owner, pk)
    assert (done["file"]["kind"], done["file"]["size"]) == ("video", len(content))
    assert (path / pk).read_bytes() == content
    assert start_upload(owner, data) == done
    other = data.model_copy(update={"size": 5})
    assert refused(start_upload, owner, other) == "idempotency_conflict"


def test_only_its_owner_continues_an_upload(owner, storage):
    pk = start_upload(owner, UploadInput(filename="a.txt", size=3, idempotency_key="only-mine"))["id"]
    other = member(owner, "adult")
    assert refused(receive_part, other, pk, 0, b"abc") == "upload_gone"
    assert refused(finish_upload, other, pk) == "upload_gone"
    cancel_upload(other, pk)
    assert FileUpload.objects.count() == 1
    cancel_upload(owner, pk)
    assert FileUpload.objects.count() == 0


def test_a_refused_file_leaves_nothing_and_an_absent_scanner_can_be_asked_again(owner, storage):
    path, scanner = storage
    scanner.side_effect = KernelError("file_scanner_unavailable", "Later", 503)
    data = UploadInput(filename="a.txt", size=3, idempotency_key="scan-later")
    pk = start_upload(owner, data)["id"]
    receive_part(owner, pk, 0, b"abc")
    assert refused(finish_upload, owner, pk) == "file_scanner_unavailable"
    scanner.side_effect = None
    assert finish_upload(owner, pk)["file"]["filename"] == "a.txt"
    scanner.side_effect = KernelError("file_unsafe", "No", 422)
    assert refused(upload, owner, b"bad", "b.txt") == "file_unsafe"
    assert FileUpload.objects.count() == 0 and FileObject.objects.count() == 1
    assert not list((path / "incoming").iterdir())


def test_a_server_that_stopped_while_saving_can_finish(owner, storage):
    path, _ = storage
    data = UploadInput(filename="a.txt", size=3, idempotency_key="crash-upload")
    pk = start_upload(owner, data)["id"]
    receive_part(owner, pk, 0, b"abc")
    # The file was moved, but the server stopped before it saved that.
    (path / "incoming" / pk).replace(path / pk)
    assert finish_upload(owner, pk)["file"]["size"] == 3
    assert (path / pk).read_bytes() == b"abc" and FileObject.objects.count() == 1


def test_a_file_cannot_change_while_it_is_checked(owner, storage):
    data = UploadInput(filename="a.txt", size=3, idempotency_key="busy-upload")
    pk = start_upload(owner, data)["id"]
    with disk.locked(disk.incoming_path(pk)):
        assert refused(receive_part, owner, pk, 0, b"abc") == "upload_busy"
        assert refused(finish_upload, owner, pk) == "upload_busy"


def test_limits_come_from_the_operator_and_count_unfinished_uploads(owner, storage):
    def begin(name, size):
        return start_upload(owner, UploadInput(filename=name, size=size, idempotency_key=uuid.uuid4().hex))

    with override_settings(FILE_MAX_MB=10):
        assert refused(begin, "a.mp4", 11 * disk.MB) == "file_size"
    # The scanner reads 100 MB at once. Only recordings can be scanned in pieces.
    assert refused(begin, "a.pdf", 96 * disk.MB) == "file_size"
    with override_settings(FILE_SCANNER="off"):
        begin("a.pdf", 96 * disk.MB)
    with override_settings(FILE_QUOTA_GB=1):
        begin("a.mp4", 499 * disk.MB)
        assert refused(begin, "b.mp4", 499 * disk.MB) == "file_quota"
    with patch("household.storage.free_bytes", return_value=5):
        assert refused(begin, "c.mp4", 6) == "disk_full"
    with override_settings(ATTACHMENTS_ENABLED=False):
        assert refused(begin, "c.mp4", 6) == "files_disabled"


def test_what_nobody_finished_or_used_goes_after_a_day(owner, storage):
    path, _ = storage
    apply(owner, [make_type(), record()])
    kept = attach(owner, b"kept", "kept.txt")
    upload(owner, b"unused", "unused.txt")
    pk = start_upload(owner, UploadInput(filename="a.txt", size=3, idempotency_key="half-upload"))["id"]
    receive_part(owner, pk, 0, b"a")
    assert purge_files() == 0
    old = timezone.now() - timedelta(days=2)
    FileObject.objects.update(created_at=old)
    FileUpload.objects.update(created_at=old)
    assert purge_files() == 2
    assert content_of(open_file(owner, kept)) == b"kept"
    assert len([p for p in path.iterdir() if p.is_file()]) == 1 and not list((path / "incoming").iterdir())


# What a file is


@pytest.mark.parametrize(
    "content,name",
    [
        (b"x", "../x.txt"),
        (b"x", "x%0A.txt"),
        (b"<svg/>", "x.svg"),
        (b"<svg/>", "x.png"),
        (b"MZ program", "x.mp4"),
        (b"\x89PNG\r\n\x1a\ncut", "x.png"),
        (b"%PDF-1.7", "x.txt"),
        (b"%PDF-1.7", "x.jpg"),
        (VIDEO, "x.heic"),
        (b"\x1a\x45\xdf\xa3\x9f\x42\x82\x88matroska", "x.webm"),
        (b"\x00", "x.txt"),
        (b"\xff\xfe", "x.csv"),
        (b"", "x.txt"),
    ],
)
def test_what_a_file_holds_decides_not_its_name(content, name):
    with pytest.raises(KernelError):
        inspect_file(content, name)


@pytest.mark.parametrize(
    "head,name,mime,saved",
    [
        ("0000001866747970717420200000000071742020", "IMG_1.MOV", "video/quicktime", "IMG_1.MOV"),
        ("000000186674797069736f6d0000020069736f6d", "a.m4a", "audio/mp4", "a.m4a"),
        ("000000186674797033677034000000006973366d", "a.mp4", "video/mp4", "a.mp4"),
        ("4944330400000000", "song.mp3", "audio/mpeg", "song.mp3"),
        ("fffb9000", "song.mp3", "audio/mpeg", "song.mp3"),
        ("4f67675300020000", "voice.oga", "audio/ogg", "voice.oga"),
        ("524946460000000057415645", "tape.wav", "audio/wav", "tape.wav"),
        ("1a45dfa39f4286810142f7810142f2810442f381084282847765626d", "a.webm", "video/webm", "a.webm"),
        ("255044462d312e370a", "Скан.PDF", "application/pdf", "Скан.PDF"),
        # iPhones convert a video or photo they send and keep its old name.
        ("000000186674797069736f6d0000020069736f6d", "clip.mov", "video/mp4", "clip.mp4"),
    ],
)
def test_phone_files_are_recognised(head, name, mime, saved):
    assert inspect_file(bytes.fromhex(head) + bytes(64), name) == (saved, mime)


def test_photos_are_shown_without_their_location(owner, storage):
    path, _ = storage
    original = PHOTO.read_bytes()
    with Image.open(PHOTO) as picture:
        assert picture.getexif().get_ifd(0x8825), "The sample must carry a location"
    done = upload(owner, original, "IMG_0001.HEIC")
    key = done["file"]["key"]
    assert (done["file"]["kind"], done["file"]["mime_type"]) == ("image", "image/heic")
    for variant, longest in (("thumb", 480), ("view", 600)):
        response = open_file(owner, key, variant)
        with Image.open(io.BytesIO(content_of(response))) as picture:
            # Turned upright, as the camera noted.
            assert picture.format == "WEBP" and picture.size == (longest * 400 // 600, longest)
            assert not picture.getexif() and "xmp" not in picture.info
    # Whoever may open the entry can still have the original.
    assert content_of(open_file(owner, key)) == original
    # Copies are made again when they are missing, for example after a restore.
    for file in (path / "previews").iterdir():
        file.unlink()
    assert open_file(owner, key, "thumb").media_type == "image/webp"


def test_a_damaged_or_huge_photo_is_refused(owner, storage):
    head = PHOTO.read_bytes()[:400]
    assert refused(upload, owner, head, "IMG_0002.HEIC") == "file_type"
    with patch("household.storage.MAX_PIXELS", 1000):
        assert refused(upload, owner, PHOTO.read_bytes(), "IMG_0003.HEIC") == "image_size"
    assert FileObject.objects.count() == 0


# Scanning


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
        scan(io.BytesIO(b"test"), 4)
    assert error.value.code == code


def test_scanner_streams_content_and_accepts_only_explicit_ok():
    sock = MagicMock()
    sock.__enter__.return_value = sock
    sock.recv.return_value = b"stream: OK\0"
    with (
        override_settings(CLAMAV_HOST="scanner", CLAMAV_PORT=3310),
        patch("socket.create_connection", return_value=sock),
    ):
        scan(io.BytesIO(b"test"), 4)
    sock.sendall.assert_any_call(struct.pack("!I", 4) + b"test")
    with (
        override_settings(CLAMAV_HOST="scanner", CLAMAV_PORT=3310),
        patch("socket.create_connection", side_effect=socket.timeout()),
        pytest.raises(KernelError) as error,
    ):
        scan(io.BytesIO(b"test"), 4)
    assert error.value.code == "file_scanner_unavailable"


def test_a_large_recording_is_scanned_in_overlapping_pieces():
    seen = []
    with (
        override_settings(FILE_SCANNER="clamav"),
        patch("household.storage.SCAN_BYTES", 10),
        patch("household.storage.SCAN_OVERLAP", 2),
        patch(
            "household.storage.scan_piece", side_effect=lambda _, start, length: seen.append((start, length))
        ),
    ):
        assert scan(io.BytesIO(bytes(25)), 25) is True
    assert seen == [(0, 10), (8, 10), (16, 9)]


def test_a_file_nobody_scanned_says_so(owner, tmp_path):
    settings = {"ATTACHMENTS_ENABLED": True, "ATTACHMENT_ROOT": str(tmp_path), "FILE_SCANNER": "off"}
    with override_settings(**settings), patch("socket.create_connection") as connect:
        apply(owner, [make_type(), record()])
        attach(owner, b"hello", "note.txt")
        assert not connect.called
        assert list_files(owner, "first")["items"][0]["scanned"] is False


# Files in a field


def entry(key="first", **data):
    return {"op": "records.create", "key": key, "type_key": "note", "data": {"title": key, **data}}


def test_a_file_comes_with_its_entry_and_leaves_with_it(owner, storage):
    apply(owner, [make_type(file_field(accept=["image"]))])
    one = upload(owner, PHOTO.read_bytes(), "one.heic")["file"]["key"]
    two = upload(owner, PHOTO.read_bytes(), "two.heic")["file"]["key"]
    # Before the entry is saved, only the person who added the file sees it.
    assert open_file(owner, one, "thumb").media_type == "image/webp"
    assert refused(open_file, member(owner, "adult"), one, "thumb") == "file_unavailable"
    made = apply(owner, [entry(photos=[one, two])])
    row = query_rows(owner, Query(type_key="note"))["rows"][0]
    assert [f["filename"] for f in row["files"]["photos"]] == ["one.heic", "two.heic"]
    assert list_files(owner, "first")["items"] == []
    assert refused(apply, owner, [{"op": "files.archive", "key": one}]) == "file_in_field"

    changed = apply(owner, [{"op": "records.update", "key": "first", "data": {"photos": [two]}}])
    assert refused(open_file, owner, one, "thumb") == "not_found"
    undo(owner, changed["id"], UndoRequest(expected_version=3, idempotency_key="photo-back"))
    assert open_file(owner, one, "thumb").media_type == "image/webp"
    # Taken out and put back by hand works too, but only in the entry it came from.
    apply(owner, [{"op": "records.update", "key": "first", "data": {"photos": None}}])
    assert refused(apply, owner, [entry("second", photos=[one])]) == "file_unavailable"
    apply(owner, [{"op": "records.update", "key": "first", "data": {"photos": [one]}}])
    assert version(owner) == 6 and made["version"] == 2


def test_a_field_takes_only_the_files_it_accepts(owner, storage):
    apply(owner, [make_type(file_field(accept=["image"]))])
    note = upload(owner, b"text", "note.txt")["file"]["key"]
    assert refused(apply, owner, [entry(photos=[note])]) == "file_kind"
    assert refused(apply, owner, [entry(photos=["file_" + "0" * 32])]) == "file_unavailable"
    assert refused(apply, owner, [entry(photos=["note.txt"])]) == "invalid_record"
    photo = upload(owner, PHOTO.read_bytes(), "one.heic")["file"]["key"]
    assert refused(apply, member(owner, "adult"), [entry(photos=[photo])]) == "file_unavailable"
    apply(owner, [entry(photos=[photo])])
    # A field can take more later, and less only while nothing would be left out.
    assert refused(apply, owner, [make_type(file_field(accept=["pdf"]))]) == "accept_in_use"
    apply(owner, [make_type(file_field(accept=["image", "pdf"]))])
    apply(owner, [make_type(file_field())])
    assert refused(apply, owner, [make_type(file_field(accept=["video"]))]) == "accept_in_use"


def test_a_file_is_seen_by_whoever_sees_its_field(owner, storage):
    apply(owner, [make_type(file_field("scan", read="adults"), file_field())])
    scanned = upload(owner, b"%PDF-1.7 scan", "scan.pdf")["file"]["key"]
    photo = upload(owner, PHOTO.read_bytes(), "one.heic")["file"]["key"]
    apply(owner, [entry(scan=[scanned], photos=[photo])])
    child = member(owner)
    assert open_file(child, photo, "thumb").media_type == "image/webp"
    assert refused(open_file, child, scanned) == "not_found"
    row = query_rows(child, Query(type_key="note"))["rows"][0]
    assert set(row["files"]) == {"photos"} and "scan" not in row["body"]["data"]


def test_files_can_be_found_and_listed_but_never_reach_a_model(owner, storage):
    apply(owner, [make_type(file_field())])
    photo = upload(owner, PHOTO.read_bytes(), "Holiday picture.heic")["file"]["key"]
    apply(owner, [entry(photos=[photo]), entry("second")])
    found = search_rows(owner, "holiday")["items"]
    assert [(item["matched"], item["record"]["key"]) for item in found] == [("photos", "first")]
    assert "Holiday picture.heic" in export_rows(owner, "note")["csv"]
    data = ImportInput(
        type_key="note", csv="title,photos\nA,b.jpg", expected_version=2, idempotency_key="csv-files"
    )
    assert refused(import_rows, owner, data) == "csv_files"
    empty = {"field": "photos", "op": "is_empty"}
    assert [r["key"] for r in query_rows(owner, Query(type_key="note", where=[empty]))["rows"]] == ["second"]
    for bad in ({"order_by": "photos"}, {"aggregate": "count", "group_by": {"field": "photos"}}):
        assert refused(query_rows, owner, Query(type_key="note", **bad)) == "invalid_query"

    rows = query_rows(owner, Query(type_key="note", where=[{**empty, "value": False}]))["rows"]
    typ = Resource.objects.get(kind="type")
    assert "photos" not in with_names(owner, typ, rows)[0]["body"]["data"]
    assert "files" not in rows[0]
    outside = query_rows(owner, Query(type_key="note"), cloud=True)["rows"]
    assert all("photos" not in row["body"]["data"] and "files" not in row for row in outside)
    saved = Resource.objects.get(kind="record", key="first")
    assert "photos" not in serialize(owner, saved, cloud=True)["body"]["data"]


# Watching


@pytest.mark.parametrize(
    "header,expected",
    [
        ("", None),
        ("bytes=0-1", (0, 1)),
        ("bytes=0-", (0, 99)),
        ("bytes=90-500", (90, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=0-1,5-6", None),
        ("pages=1-2", None),
    ],
)
def test_a_player_asks_for_part_of_a_file(header, expected):
    assert asked_range(header, 100) == expected


def test_a_part_that_does_not_exist_is_refused():
    assert refused(asked_range, "bytes=100-", 100) == "file_range"
    assert asked_range("bytes=0-", 10**9) == (0, 4 * 1024 * 1024 - 1)


def test_a_video_plays_before_it_has_arrived_and_is_checked_each_time(owner, storage):
    content = VIDEO + bytes(1000)
    apply(owner, [make_type(file_field())])
    key = upload(owner, content, "clip.mp4")["file"]["key"]
    apply(owner, [entry(photos=[key])])
    part = open_file(owner, key, "view", HTTP_RANGE="bytes=10-19")
    assert (part.status_code, part.content) == (206, content[10:20])
    assert part.headers["Content-Range"] == f"bytes 10-19/{len(content)}"
    assert part.media_type == "video/mp4" and "no-cache" in part.headers["Cache-Control"]
    tag = part.headers["ETag"]
    assert open_file(owner, key, "view", HTTP_IF_NONE_MATCH=tag).status_code == 304
    changed = open_file(owner, key, "view", HTTP_RANGE="bytes=10-19", HTTP_IF_RANGE='"other"')
    assert content_of(changed) == content
    assert refused(open_file, owner, key, "thumb") == "file_unavailable"
    apply(owner, [{"op": "records.archive", "key": "first"}])
    assert refused(open_file, owner, key, "view", HTTP_IF_NONE_MATCH=tag) == "not_found"


# Space


def test_an_owner_deletes_removed_files_for_good(owner, storage):
    path, _ = storage
    apply(owner, [make_type(file_field())])
    keys = [upload(owner, PHOTO.read_bytes(), f"{n}.heic")["file"]["key"] for n in range(3)]
    apply(owner, [entry(photos=keys[:2]), entry("second", photos=keys[2:])])
    size = len(PHOTO.read_bytes())
    assert space(owner)["removed"] == {"count": 0, "bytes": 0}
    taken = apply(owner, [{"op": "records.update", "key": "first", "data": {"photos": keys[:1]}}])
    apply(owner, [{"op": "records.archive", "key": "second"}])
    assert space(owner)["removed"] == {"count": 2, "bytes": 2 * size}
    adult = member(owner, "adult")
    assert "removed" not in space(adult)
    assert refused(empty_removed, adult, EmptyInput(count=2)) == "forbidden"
    assert refused(empty_removed, owner, EmptyInput(count=1)) == "files_changed"
    assert empty_removed(owner, EmptyInput(count=2))["used_bytes"] == size
    assert len([p for p in path.iterdir() if p.is_file()]) == 1
    assert len(list((path / "previews").iterdir())) == 2
    # What is gone is said, never shown as if it were there.
    request = UndoRequest(expected_version=version(owner), idempotency_key="too-late-now")
    assert refused(undo, owner, taken["id"], request) == "file_gone"
    apply(owner, [{"op": "records.restore", "key": "second"}])
    row = query_rows(owner, Query(type_key="note", where=[{"field": "title", "op": "eq", "value": "second"}]))
    assert row["rows"][0]["files"]["photos"][0]["missing"] is True
