"""Private files: who may add, see and remove them. storage.py keeps and checks the bytes.

A file arrives in parts, is checked, and then waits. A saved change puts it into an entry, so history,
undo and permissions are those of the entry.
"""

import os
import re
import uuid
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django_bolt import Request, Response
from django_bolt.responses import FileResponse
from pydantic import Field

from household_sdk.contracts import Contract, Key

from . import storage
from .attachment_models import FileObject, FileUpload
from .kernel import (
    fail,
    field_visible,
    get_resource,
    require_read,
    require_write,
    resources,
    transaction_actor,
    write_resource,
)
from .models import DeviceSession, Household, Member
from .storage import inspect_file  # noqa: F401  (the purposes in tests/v1 check single files with it)

# Below the 8 MB limit of one request, and small enough to repeat after a lost connection.
PART_BYTES = 5 * storage.MB
# One answer to a player asking for part of a video. It asks again for the rest.
RANGE_BYTES = 4 * storage.MB
WAITING = timedelta(days=1)
NAMESPACE = uuid.UUID("bef6b3ef-6650-4e96-adee-b842031af2b5")
TICKET = "household.file"
TICKET_SECONDS = 12 * 3600


class UploadInput(Contract):
    filename: str = Field(min_length=1, max_length=400)
    size: int = Field(ge=1)
    # Only for a file beside an entry. A file for a field waits until the entry is saved.
    record_key: Key | None = None
    idempotency_key: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_:-]+$")


class EmptyInput(Contract):
    count: int = Field(ge=1)


def file_key(file_id):
    return "file_" + uuid.UUID(str(file_id)).hex


def file_id(key):
    try:
        return uuid.UUID(hex=key.removeprefix("file_"))
    except ValueError:
        return None


def quota_bytes():
    return settings.FILE_QUOTA_GB * 1024 * storage.MB


def limits():
    return {
        "enabled": settings.ATTACHMENTS_ENABLED,
        "max_bytes": settings.FILE_MAX_MB * storage.MB,
        "part_bytes": PART_BYTES,
    }


def metadata(actor, key, body, missing=False):
    kind = storage.kind_of(body["mime_type"])
    item = {
        "key": key,
        "kind": kind,
        **{name: body[name] for name in ("filename", "mime_type", "size", "created_at")},
        "scanned": body.get("scanned", True),
    }
    if missing:
        item["missing"] = True
    elif device := getattr(actor, "device", None):
        # Pictures and players cannot send the sign-in of a Telegram app, so their address carries proof.
        held = {"d": str(device), "h": str(actor.household_id), "f": key}
        item["ticket"] = signing.dumps(held, salt=TICKET)
    return item


def body_of(file):
    return {
        "file_id": str(file.id),
        "filename": file.filename,
        "mime_type": file.mime_type,
        "size": file.size,
        "scanned": file.scanned,
        "created_at": file.created_at.isoformat(),
    }


def described(actor, rows):
    """What people may know about these attachments, by key. Bytes deleted for good are marked."""
    rows = list(rows)
    kept = {
        str(pk)
        for pk in FileObject.objects.filter(
            household_id=actor.household_id, pk__in=[row.body["file_id"] for row in rows]
        ).values_list("pk", flat=True)
    }
    return {row.key: metadata(actor, row.key, row.body, row.body["file_id"] not in kept) for row in rows}


def add_files(actor, typ, items):
    """Say what each file in these rows is, so a screen can show it."""
    names = [f["key"] for f in typ.body["fields"] if f["kind"] == "file"]
    keys = {key for item in items for name in names for key in item["body"]["data"].get(name) or []}
    if not keys:
        return items
    known = described(actor, resources(actor).filter(kind="attachment", archived=False, key__in=keys))
    for item in items:
        for name in names:
            if value := item["body"]["data"].get(name):
                item.setdefault("files", {})[name] = [known[key] for key in value if key in known]
    return items


def file_names(actor, fields, rows):
    """The names of the files in these saved entries, by key."""
    names = [f["key"] for f in fields if f["kind"] == "file"]
    keys = {key for row in rows for name in names for key in row.body["data"].get(name) or []}
    found = resources(actor).filter(kind="attachment", archived=False, key__in=keys) if keys else ()
    return {row.key: row.body["filename"] for row in found}


# Changes inside the kernel


def waiting_file(actor, pk):
    """A checked file this person added and nothing uses yet."""
    file = (
        FileObject.objects.filter(pk=pk, household_id=actor.household_id, actor=actor, used=False).first()
        if pk
        else None
    )
    if not file or file.created_at < timezone.now() - WAITING or not storage.object_path(file.id).is_file():
        fail("file_unavailable", "This file is no longer waiting. Add it again.", 404)
    return file


def place(actor, key, file, record_key, changes, field=None):
    body = {"record_key": record_key, **body_of(file), **({"field": field} if field else {})}
    write_resource(actor, "attachment", key, body, changes, create=True)
    file.used = True
    file.save(update_fields=["used"])


def place_files(actor, typ, key, data, before, changes):
    """Bring the files of an entry in line with its fields, in the same change as the entry itself."""
    for field in typ.body["fields"]:
        if field["kind"] != "file":
            continue
        name = field["key"]
        now, earlier = data.get(name) or [], (before or {}).get(name) or []
        for item in now:
            if item in earlier:
                continue
            old = resources(actor).filter(kind="attachment", key=item).first()
            if old is None:
                file = waiting_file(actor, file_id(item))
                check_accepted(field, file.mime_type)
                place(actor, item, file, key, changes, name)
            elif (old.body["record_key"], old.body.get("field")) == (key, name):
                write_resource(actor, "attachment", item, old.body, changes)
            else:
                fail("file_unavailable", "This file belongs to another entry. Add it again.", 404)
        for item in earlier:
            old = resources(actor).filter(kind="attachment", key=item, archived=False).first()
            if item not in now and old:
                write_resource(actor, "attachment", item, old.body, changes, archived=True)


def check_accepted(field, mime):
    if field.get("accept") and storage.kind_of(mime) not in field["accept"]:
        fail(
            "file_kind",
            f"{field['label']} does not take this kind of file",
            422,
            {"field": field["label"]},
        )


def require_room(actor, body, key):
    """Before a file comes into an entry, or back into it."""
    if not FileObject.objects.filter(pk=body["file_id"], household_id=actor.household_id).exists():
        fail("file_gone", "This file was deleted for good", 409)
    others = resources(actor).filter(kind="attachment", archived=False, body__record_key=body["record_key"])
    if others.exclude(key=key).count() >= 20:
        fail("file_limit", "An entry can have at most 20 files", 422, {"limit": 20})


def apply_file_op(actor, op, changes):
    if op.op == "files.attach":
        file = waiting_file(actor, op.upload_id)
        record = get_resource(actor, "record", file.record_key)
        require_write(actor, record)
        place(actor, op.key, file, file.record_key, changes)
        return
    obj = get_resource(actor, "attachment", op.key, archived=True)
    require_write(actor, obj)
    if obj.body.get("field"):
        fail("file_in_field", "Change this file by editing its entry", 422)
    write_resource(actor, "attachment", op.key, obj.body, changes, archived=op.op == "files.archive")


# Adding a file


def may_add(actor, record_key):
    if not settings.ATTACHMENTS_ENABLED:
        fail("files_disabled", "Files are not enabled on this installation.", 503)
    _, actor = transaction_actor(actor)
    if actor.role == "viewer":
        fail("forbidden", "This member has read-only access", 403)
    if record_key:
        record = get_resource(actor, "record", record_key)
        require_read(actor, record)
        require_write(actor, record)
    return actor


def used_bytes(household_id, besides=None):
    kept = FileObject.objects.filter(household_id=household_id).aggregate(size=Sum("size"))["size"] or 0
    coming = FileUpload.objects.filter(household_id=household_id).exclude(pk=besides)
    return kept + (coming.aggregate(size=Sum("size"))["size"] or 0)


def require_space(actor, size, besides=None):
    if used_bytes(actor.household_id, besides) + size > quota_bytes():
        limit = settings.FILE_QUOTA_GB
        fail("file_quota", f"Files of this household can use at most {limit} GB.", 422, {"max_gb": limit})


def finished(actor, file):
    return {"id": str(file.id), "file": metadata(actor, file_key(file.id), body_of(file))}


@transaction.atomic
def start_upload(actor, data):
    """Begin, or find out how far an interrupted upload came. The same key continues the same file."""
    actor = may_add(actor, data.record_key)
    filename = storage.check_name(data.filename)
    storage.check_size(data.size, storage.kind_of(storage.ENDINGS[os.path.splitext(filename)[1].lower()]))
    pk = uuid.uuid5(NAMESPACE, f"{actor.household_id}:{actor.pk}:{data.idempotency_key}")
    record_key = data.record_key or ""
    if file := FileObject.objects.filter(pk=pk).first():
        if (file.size, file.record_key) != (data.size, record_key):
            fail("idempotency_conflict", "The upload key was already used for a different file.", 409)
        return finished(actor, file)
    row = FileUpload.objects.filter(pk=pk).first()
    if row is None:
        require_space(actor, data.size)
        if storage.free_bytes() < data.size:
            fail("disk_full", "The server has no room for this file.", 507)
        row = FileUpload.objects.create(
            id=pk,
            household_id=actor.household_id,
            actor=actor,
            record_key=record_key,
            filename=filename,
            size=data.size,
        )
    elif (row.size, row.record_key, row.filename) != (data.size, record_key, filename):
        fail("idempotency_conflict", "The upload key was already used for a different file.", 409)
    return {"id": str(pk), "received": row.received, "part_bytes": PART_BYTES}


@transaction.atomic
def own_upload(actor, pk):
    _, actor = transaction_actor(actor)
    row = FileUpload.objects.filter(pk=pk, household_id=actor.household_id, actor=actor).first()
    if row is None:
        fail("upload_gone", "This upload is no longer waiting. Start it again.", 404)
    return row


def receive_part(actor, pk, offset, content):
    own_upload(actor, pk)
    with storage.locked(storage.incoming_path(pk)) as stream:
        row = own_upload(actor, pk)
        if offset != row.received:
            fail("upload_offset", "Continue from the last saved part.", 409, {"received": row.received})
        if not 0 < len(content) <= min(PART_BYTES, row.size - offset):
            fail("file_size", "This part does not fit the announced file.", 413, {"max_mb": 5})
        stream.seek(offset)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        with transaction.atomic():
            transaction_actor(actor)
            FileUpload.objects.filter(pk=pk).update(received=offset + len(content))
    return {"received": offset + len(content)}


def finish_upload(actor, pk):
    """Check the whole file, then keep it. A repeated call returns the file it already kept."""
    if file := kept_file(actor, pk):
        return finished(actor, file)
    row = own_upload(actor, pk)
    source, final = storage.incoming_path(pk), storage.object_path(pk)
    with storage.locked(source) as stream:
        if file := kept_file(actor, pk):
            source.unlink(missing_ok=True)
            return finished(actor, file)
        if os.fstat(stream.fileno()).st_size == 0 and final.is_file():
            # The server stopped after it moved the file and before it saved that.
            final.replace(source)
            return finish_upload(actor, pk)
        if row.received != row.size or os.fstat(stream.fileno()).st_size != row.size:
            fail("upload_offset", "Continue from the last saved part.", 409, {"received": row.received})
        try:
            filename, mime = storage.inspect_stream(stream, row.size, row.filename)
            scanned = storage.scan(stream, row.size)
            if storage.kind_of(mime) == "image":
                stream.seek(0)
                storage.make_previews(stream, pk)
        except Exception as error:
            # Another try cannot help a file that was refused. An absent scanner can come back.
            if getattr(error, "code", "") not in ("file_scanner_unavailable", ""):
                cancel_upload(actor, pk)
            raise
        checksum = storage.digest_of(stream)
        with transaction.atomic():
            current = may_add(actor, row.record_key)
            require_space(current, row.size, pk)
            file = FileObject.objects.create(
                id=pk,
                household_id=current.household_id,
                actor=current,
                record_key=row.record_key,
                filename=filename,
                mime_type=mime,
                size=row.size,
                sha256=checksum,
                scanned=scanned,
            )
            FileUpload.objects.filter(pk=pk).delete()
            source.replace(final)
            storage.sync_directory(final.parent)
        return finished(actor, file)


@transaction.atomic
def kept_file(actor, pk):
    _, actor = transaction_actor(actor)
    return FileObject.objects.filter(pk=pk, household_id=actor.household_id, actor=actor).first()


def cancel_upload(actor, pk):
    with transaction.atomic():
        _, actor = transaction_actor(actor)
        found = FileUpload.objects.filter(pk=pk, household_id=actor.household_id, actor=actor).delete()[0]
    if found:
        storage.incoming_path(pk).unlink(missing_ok=True)
    return {"cancelled": bool(found)}


# Looking at files


@transaction.atomic
def list_files(actor, key):
    """The files beside an entry. Those in its fields come with the entry."""
    _, actor = transaction_actor(actor)
    require_read(actor, get_resource(actor, "record", key))
    rows = resources(actor).filter(kind="attachment", archived=False, body__record_key=key)
    items = described(actor, rows.filter(body__field__isnull=True).order_by("key"))
    return {**limits(), "items": list(items.values())}


@transaction.atomic
def file_to_show(actor, key):
    """Permission is checked again for every picture and every part of a video."""
    _, actor = transaction_actor(actor)
    obj = resources(actor).filter(kind="attachment", key=key).first()
    files = FileObject.objects.filter(household_id=actor.household_id)
    if obj:
        require_read(actor, obj)
        file = files.filter(pk=obj.body["file_id"], used=True).first()
    else:
        # People see what they just added before they save the entry.
        file = files.filter(pk=file_id(key), used=False, actor=actor).first()
    if file is None or not storage.object_path(file.id).is_file():
        fail("file_unavailable", "The file is unavailable.", 404)
    return file


def readable_field(actor, obj):
    """A file in a field is seen by whoever may see that field."""
    name = obj.body.get("field")
    if not name:
        return True
    record = resources(actor).filter(kind="record", key=obj.body["record_key"]).first()
    typ = resources(actor).filter(kind="type", key=record.body["type_key"]).first()
    field = next((f for f in typ.body["fields"] if f["key"] == name), None)
    return bool(field and field_visible(actor, field, record.owner_id))


def ticket_actor(ticket, key):
    """The person a picture address was made for, while their Telegram session lasts."""
    try:
        held = signing.loads(ticket, salt=TICKET, max_age=TICKET_SECONDS)
    except signing.BadSignature:
        held = {}
    device = (
        held.get("f") == key
        and DeviceSession.objects.filter(
            pk=held["d"], revoked_at=None, expires_at__gt=timezone.now(), user__is_active=True
        ).first()
    )
    actor = device and (
        Member.objects.select_related("user", "household")
        .filter(
            user_id=device.user_id,
            household_id=held["h"],
            is_active=True,
            household__deleted_at__isnull=True,
        )
        .first()
    )
    if not actor:
        fail("unauthorized", "Open this file from the app again.", 401)
    return actor


def asked_range(header, size):
    """The first and last byte a player asks for. None means the whole file."""
    found = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", header.strip())
    if not found or not any(found.groups()):
        return None
    first, last = found.groups()
    if not first:
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(int(last) if last else size - 1, size - 1)
    if start > end:
        fail("file_range", "That part of the file does not exist.", 416)
    return start, min(end, start + RANGE_BYTES - 1)


def show_file(actor, key, variant, request):
    file = file_to_show(actor, key)
    image = storage.kind_of(file.mime_type) == "image"
    path, mime = storage.object_path(file.id), file.mime_type
    if not path.is_file():
        # The operator left this kind out of the backup that was restored.
        fail("file_unavailable", "This file is not on the server.", 404)
    if variant != "download" and image:
        path, mime = storage.preview_path(file.id, variant), "image/webp"
        if not path.is_file():
            # Added before this version, or restored from a backup, which leaves out what can be remade.
            with storage.object_path(file.id).open("rb") as stream:
                storage.make_previews(stream, file.id)
    elif variant == "thumb":
        fail("file_unavailable", "This file has no small picture.", 404)
    tag = f'"{file.sha256[:32]}-{variant}"'
    headers = {
        # Nothing may be shown again without asking whether this person still may see it.
        "Cache-Control": "private, no-cache",
        "ETag": tag,
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'",
    }
    if variant == "download":
        mime = "application/octet-stream"
        headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(file.filename)
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    elif mime.startswith("text/"):
        mime = "text/plain; charset=utf-8"
    if request.META.get("HTTP_IF_NONE_MATCH") == tag:
        return Response(content=b"", media_type=mime, status_code=304, headers=headers)
    size = path.stat().st_size
    part = None
    if request.META.get("HTTP_IF_RANGE", tag) == tag:
        part = asked_range(request.META.get("HTTP_RANGE", ""), size)
    if part is None:
        return FileResponse(str(path), media_type=mime, headers=headers)
    start, end = part
    with path.open("rb") as stream:
        stream.seek(start)
        content = stream.read(end - start + 1)
    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(content=content, media_type=mime, status_code=206, headers=headers)


# Space


def removed_files(actor):
    """Files taken out of an entry, or whose entry was removed. They wait for an undo."""
    rows = list(resources(actor).filter(kind="attachment"))
    parents = {row.body["record_key"] for row in rows if not row.archived}
    gone = set(
        resources(actor).filter(kind="record", archived=True, key__in=parents).values_list("key", flat=True)
    )
    ids = [row.body["file_id"] for row in rows if row.archived or row.body["record_key"] in gone]
    return FileObject.objects.filter(household_id=actor.household_id, pk__in=ids, used=True)


@transaction.atomic
def space(actor):
    _, actor = transaction_actor(actor)
    result = {**limits(), "used_bytes": used_bytes(actor.household_id), "quota_bytes": quota_bytes()}
    if actor.role == "owner":
        removed = list(removed_files(actor).values_list("size", flat=True))
        result["removed"] = {"count": len(removed), "bytes": sum(removed)}
    return result


def empty_removed(actor, data):
    """Delete removed files for good. History keeps their names, and undo cannot bring them back."""
    with transaction.atomic():
        _, actor = transaction_actor(actor)
        if actor.role != "owner":
            fail("forbidden", "Only an owner can delete files for good", 403)
        ids = list(removed_files(actor).values_list("pk", flat=True))
        if len(ids) != data.count:
            fail("files_changed", "The removed files changed. Look at them again.", 409)
        FileObject.objects.filter(household_id=actor.household_id, pk__in=ids).delete()
    for pk in ids:
        storage.remove_file(pk)
    return space(actor)


def purge_files():
    """Uploads nobody finished, and files nobody used, go after a day."""
    from .integrations import set_scope

    old, removed = timezone.now() - WAITING, 0
    for home_id in Household.objects.order_by("id").values_list("id", flat=True).iterator():
        with transaction.atomic():
            set_scope(home_id)
            unused = FileObject.objects.filter(household_id=home_id, used=False, created_at__lt=old)
            uploads = FileUpload.objects.filter(household_id=home_id, created_at__lt=old)
            ids, coming = (
                list(unused.values_list("pk", flat=True)),
                list(uploads.values_list("pk", flat=True)),
            )
            unused.delete()
            uploads.delete()
        for pk in ids:
            storage.remove_file(pk)
        for pk in coming:
            storage.incoming_path(pk).unlink(missing_ok=True)
        removed += len(ids) + len(coming)
    return removed


def register_attachment_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/files")
    @db_endpoint
    def summary(request: Request):
        return space(actor_for(request))

    @api.post("/api/files/empty")
    @db_endpoint
    def empty(request: Request):
        return empty_removed(actor_for(request), EmptyInput.model_validate_json(request.body))

    @api.get("/api/records/{key}/attachments")
    @db_endpoint
    def listing(request: Request, key: str):
        return list_files(actor_for(request), key)

    @api.post("/api/files/uploads")
    @db_endpoint
    def start(request: Request):
        return start_upload(actor_for(request), UploadInput.model_validate_json(request.body))

    @api.post("/api/files/uploads/{upload_id}/parts")
    @db_endpoint
    def part(request: Request, upload_id: uuid.UUID):
        offset = request.META.get("HTTP_X_UPLOAD_OFFSET", "")
        if not re.fullmatch(r"\d{1,15}", offset):
            fail("invalid_request", "Say where this part begins.", 422)
        return receive_part(actor_for(request), upload_id, int(offset), request.body)

    @api.post("/api/files/uploads/{upload_id}/finish")
    @db_endpoint
    def finish(request: Request, upload_id: uuid.UUID):
        return finish_upload(actor_for(request), upload_id)

    @api.post("/api/files/uploads/{upload_id}/cancel")
    @db_endpoint
    def cancel(request: Request, upload_id: uuid.UUID):
        return cancel_upload(actor_for(request), upload_id)

    @api.get("/api/files/{key}/{variant}")
    @db_endpoint
    def show(request: Request, key: str, variant: str, ticket: str = ""):
        if variant not in ("thumb", "view", "download"):
            fail("not_found", "Resource not found or unavailable", 404)
        actor = ticket_actor(ticket, key) if ticket else actor_for(request)
        return show_file(actor, key, variant, request)
