"""Authenticated private file storage, fail-closed scanning and ledger-backed changes."""

import hashlib
import io
import os
import socket
import struct
import time
import unicodedata
import uuid
import warnings
from pathlib import Path
from urllib.parse import quote, unquote

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django_bolt import Request, Response
from PIL import Image
from pydantic import Field

from household_sdk.contracts import ChangeRequest, Contract

from .attachment_models import FileObject
from .kernel import (
    execute,
    fail,
    get_resource,
    require_read,
    require_write,
    resources,
    transaction_actor,
    write_resource,
)

MAX_BYTES = 5 * 1024 * 1024
QUOTA_BYTES = 100 * 1024 * 1024
NAMESPACE = uuid.UUID("bef6b3ef-6650-4e96-adee-b842031af2b5")


class FileChange(Contract):
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_:-]+$")


def object_path(file_id):
    # The UUID originates in the database, never a caller-supplied filesystem path.
    return Path(settings.ATTACHMENT_ROOT) / str(uuid.UUID(str(file_id)))


def scan_content(content):
    deadline = time.monotonic() + 30
    try:
        with socket.create_connection((settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=5) as sock:
            sock.settimeout(5)
            sock.sendall(b"zINSTREAM\0")
            for start in range(0, len(content), 65536):
                sock.settimeout(max(0.01, min(5, deadline - time.monotonic())))
                chunk = content[start : start + 65536]
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(b"\0\0\0\0")
            response = b""
            while b"\0" not in response and len(response) < 1024:
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                sock.settimeout(max(0.01, min(5, deadline - time.monotonic())))
                chunk = sock.recv(1024)
                if not chunk:
                    break
                response += chunk
    except (OSError, TimeoutError):
        fail("file_scanner_unavailable", "File scanning is unavailable. Try again later.", 503)
    result = response.rstrip(b"\0\n")
    if result.endswith(b" FOUND"):
        fail("file_unsafe", "The file was rejected by the security scanner.", 422)
    if result != b"stream: OK":
        fail("file_scanner_unavailable", "File scanning did not complete successfully.", 503)


def inspect_file(content, filename):
    filename = unicodedata.normalize("NFC", unquote(filename))
    if (
        not filename
        or len(filename) > 120
        or any(c in filename for c in ("/", "\\"))
        or any(unicodedata.category(c).startswith("C") for c in filename)
    ):
        fail(
            "file_name", "Use a filename of at most 120 characters without paths or control characters.", 422
        )
    if not content or len(content) > MAX_BYTES:
        fail("file_size", "Files must contain between 1 byte and 5 MB.", 413, {"max_mb": 5})
    suffix = Path(filename).suffix.lower()
    if suffix in (".png", ".jpg", ".jpeg"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as picture:
                    expected = "PNG" if suffix == ".png" else "JPEG"
                    if picture.format != expected or picture.width * picture.height > 20_000_000:
                        raise ValueError()
                    picture.verify()
            mime = "image/png" if suffix == ".png" else "image/jpeg"
        except Exception:
            fail("file_type", "The image is invalid or exceeds 20 million pixels.", 422)
    elif suffix == ".pdf" and content.startswith(b"%PDF-"):
        mime = "application/pdf"
    elif suffix in (".txt", ".csv"):
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            fail("file_type", "Text and CSV files must use UTF-8.", 422)
        if any(ord(c) < 32 and c not in "\t\r\n" for c in decoded):
            fail("file_type", "The text file contains binary data.", 422)
        mime = "text/plain" if suffix == ".txt" else "text/csv"
    else:
        fail("file_type", "Supported files are PNG, JPEG, PDF, TXT and CSV.", 422)
    return filename, mime


def metadata(obj):
    return {"key": obj.key, **{k: obj.body[k] for k in ("filename", "mime_type", "size", "created_at")}}


@transaction.atomic
def authorize_record(actor, key, write=False):
    _, actor = transaction_actor(actor)
    record = get_resource(actor, "record", key)
    require_read(actor, record)
    if write:
        require_write(actor, record)
    return actor


def apply_file_op(actor, op, changes):
    if op.op == "files.attach":
        file = FileObject.objects.filter(
            pk=op.upload_id, household_id=actor.household_id, actor=actor
        ).first()
        if not file or file.used or (timezone.now() - file.created_at).total_seconds() > 300:
            fail("file_unavailable", "The scanned upload is unavailable.", 404)
        record = get_resource(actor, "record", file.record_key)
        require_write(actor, record)
        if not object_path(file.id).is_file():
            fail("file_unavailable", "The file is unavailable.", 404)
        body = {
            "record_key": file.record_key,
            "file_id": str(file.id),
            "filename": file.filename,
            "mime_type": file.mime_type,
            "size": file.size,
            "created_at": file.created_at.isoformat(),
        }
        write_resource(actor, "attachment", op.key, body, changes, create=True)
        file.used = True
        file.save(update_fields=["used"])
    else:
        obj = get_resource(actor, "attachment", op.key, archived=True)
        require_write(actor, obj)
        write_resource(actor, "attachment", op.key, obj.body, changes, archived=op.op == "files.archive")


@transaction.atomic
def list_files(actor, key):
    actor = authorize_record(actor, key)
    return {
        "enabled": settings.ATTACHMENTS_ENABLED,
        "max_bytes": MAX_BYTES,
        "items": [
            metadata(f)
            for f in resources(actor)
            .filter(kind="attachment", archived=False, body__record_key=key)
            .order_by("key")
        ],
    }


def require_upload_capacity(actor, key, size):
    used = FileObject.objects.filter(household_id=actor.household_id).aggregate(size=Sum("size"))["size"] or 0
    if used + size > QUOTA_BYTES:
        fail("file_quota", "The household file storage limit is 100 MB.", 422, {"max_mb": 100})
    if resources(actor).filter(kind="attachment", archived=False, body__record_key=key).count() >= 20:
        fail("file_limit", "A record can have at most 20 active attachments.", 422, {"limit": 20})


def upload_file(actor, key, content, filename, data):
    if not settings.ATTACHMENTS_ENABLED:
        fail("files_disabled", "File attachments are not enabled.", 503)
    actor = authorize_record(actor, key, write=True)
    filename, mime = inspect_file(content, filename)
    content_hash = hashlib.sha256(content).hexdigest()
    file_id = uuid.uuid5(NAMESPACE, f"{actor.household_id}:{actor.pk}:{data.idempotency_key}")
    attachment_key = "file_" + file_id.hex
    # The operation includes a deterministic UUID. Verify the corresponding file
    # digest/metadata before replaying so a reused request key cannot change bytes.
    with transaction.atomic():
        transaction_actor(actor)
        old = FileObject.objects.filter(pk=file_id).first()
        if old:
            if (old.sha256, old.record_key, old.filename) != (content_hash, key, filename):
                fail("idempotency_conflict", "The upload key was already used for a different file.", 409)
        else:
            require_upload_capacity(actor, key, len(content))
    # Scan outside the household transaction. Recheck capacity and authorization
    # when committing, since another upload may finish during this scan.
    if not old:
        scan_content(content)
    created_path = None
    try:
        with transaction.atomic():
            actor = authorize_record(actor, key, write=True)
            old = FileObject.objects.filter(pk=file_id).first()
            if old and (old.sha256, old.record_key, old.filename) != (content_hash, key, filename):
                fail("idempotency_conflict", "The upload key was already used for a different file.", 409)
            if not old:
                require_upload_capacity(actor, key, len(content))
                path = object_path(file_id)
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # Atomic create never overwrites an existing private object.
                # Under the household lock, no metadata row means this UUID path
                # is an orphan from a crashed upload. Reconcile it before retrying.
                path.unlink(missing_ok=True)
                with path.open("xb") as output:
                    created_path = path
                    path.chmod(0o600)
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
                directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                FileObject.objects.create(
                    id=file_id,
                    household_id=actor.household_id,
                    actor=actor,
                    record_key=key,
                    filename=filename,
                    mime_type=mime,
                    size=len(content),
                    sha256=content_hash,
                )
            request = ChangeRequest.model_validate(
                {
                    "expected_version": data.expected_version,
                    "idempotency_key": data.idempotency_key,
                    "summary": "Attachment added",
                    "operations": [{"op": "files.attach", "key": attachment_key, "upload_id": str(file_id)}],
                }
            )
            change = execute(actor, request, source="attachment")
            obj = get_resource(actor, "attachment", attachment_key, archived=True)
            return {"attachment": metadata(obj), "change": change}
    except Exception:
        if created_path:
            cleanup_uncommitted(actor, file_id, created_path)
        raise


def cleanup_uncommitted(actor, file_id, path):
    # A lost commit acknowledgement does not prove the transaction rolled back.
    # Recheck with a fresh locked transaction; preserve bytes if the database is
    # unavailable or confirms a committed object. A later retry reconciles orphans.
    try:
        with transaction.atomic():
            transaction_actor(actor)
            if not FileObject.objects.filter(pk=file_id).exists():
                path.unlink(missing_ok=True)
    except Exception:
        pass


@transaction.atomic
def download_file(actor, key):
    _, actor = transaction_actor(actor)
    obj = get_resource(actor, "attachment", key)
    require_read(actor, obj)
    file = FileObject.objects.filter(
        pk=obj.body["file_id"], household_id=actor.household_id, used=True
    ).first()
    if not file:
        fail("file_unavailable", "The file is unavailable.", 404)
    try:
        content = object_path(file.id).read_bytes()
    except OSError:
        fail("file_unavailable", "The file is unavailable.", 404)
    if hashlib.sha256(content).hexdigest() != file.sha256:
        fail("file_unavailable", "The file failed its integrity check.", 503)
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(file.filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


def register_attachment_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/records/{key}/attachments")
    @db_endpoint
    def listing(request: Request, key: str):
        return list_files(actor_for(request), key)

    @api.post("/api/records/{key}/attachments")
    @db_endpoint
    def upload(request: Request, key: str):
        version = request.META.get("HTTP_X_EXPECTED_VERSION", "")
        if not version.isascii() or not version.isdecimal() or len(version) > 15:
            fail("invalid_request", "Supply a valid expected household version.", 422)
        data = FileChange.model_validate(
            {
                "expected_version": int(version),
                "idempotency_key": request.META.get("HTTP_X_IDEMPOTENCY_KEY"),
            }
        )
        return upload_file(
            actor_for(request), key, request.body, request.META.get("HTTP_X_FILE_NAME", ""), data
        )

    @api.get("/api/attachments/{key}/download")
    @db_endpoint
    def download(request: Request, key: str):
        return download_file(actor_for(request), key)

    @api.post("/api/attachments/{key}/archive")
    @db_endpoint
    def archive(request: Request, key: str):
        data = FileChange.model_validate_json(request.body)
        return execute(
            actor_for(request),
            ChangeRequest.model_validate(
                {
                    **data.model_dump(),
                    "summary": "Attachment archived",
                    "operations": [{"op": "files.archive", "key": key}],
                }
            ),
            source="attachment",
        )
