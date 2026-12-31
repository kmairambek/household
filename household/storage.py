"""Private files on disk: what they are, whether they are safe, and small copies to look at.

Nothing here knows who may see a file. attachments.py decides that before it calls this module.
"""

import codecs
import fcntl
import hashlib
import io
import os
import shutil
import socket
import struct
import threading
import time
import unicodedata
import uuid
import warnings
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from pi_heif import register_heif_opener
from PIL import Image, ImageOps

from .kernel import fail

register_heif_opener()

MB = 1024 * 1024
# The scanner reads at most 100 MB at once.
SCAN_BYTES = 95 * MB
SCAN_OVERLAP = MB
# A 48 megapixel phone photo fits.
MAX_PIXELS = 60_000_000
# The longest side of each copy, in pixels.
PREVIEWS = {"thumb": 480, "view": 2048}
# Leave room for the database and the system when the disk fills up.
SPARE_BYTES = 1024 * MB

# What a file is, and the endings it may have. The first ending is used when a name has the wrong one.
TYPES = {
    "image/png": ("image", ".png"),
    "image/jpeg": ("image", ".jpg", ".jpeg"),
    "image/webp": ("image", ".webp"),
    "image/heic": ("image", ".heic", ".heif"),
    "video/mp4": ("video", ".mp4", ".m4v"),
    "video/quicktime": ("video", ".mov"),
    "video/webm": ("video", ".webm"),
    "audio/mpeg": ("audio", ".mp3"),
    "audio/mp4": ("audio", ".m4a"),
    # Voice messages saved from a messenger.
    "audio/ogg": ("audio", ".ogg", ".oga", ".opus"),
    "audio/wav": ("audio", ".wav"),
    "application/pdf": ("pdf", ".pdf"),
    "text/plain": ("text", ".txt"),
    "text/csv": ("text", ".csv"),
}
ENDINGS = {ending: mime for mime, (_, *endings) in TYPES.items() for ending in endings}

# One large photo at a time keeps memory bounded.
decoding = threading.Semaphore(1)


def kind_of(mime):
    """image, video, audio, pdf or text: the words a file field accepts."""
    return TYPES[mime][0]


def object_path(file_id):
    # The UUID originates in the database, never a caller-supplied filesystem path.
    return Path(settings.ATTACHMENT_ROOT) / str(uuid.UUID(str(file_id)))


def incoming_path(upload_id):
    return Path(settings.ATTACHMENT_ROOT) / "incoming" / str(uuid.UUID(str(upload_id)))


def preview_path(file_id, size):
    return Path(settings.ATTACHMENT_ROOT) / "previews" / f"{uuid.UUID(str(file_id))}.{size}.webp"


def remove_file(file_id):
    for path in (object_path(file_id), *(preview_path(file_id, size) for size in PREVIEWS)):
        path.unlink(missing_ok=True)


def free_bytes():
    root = Path(settings.ATTACHMENT_ROOT)
    return shutil.disk_usage(root if root.exists() else root.parent).free - SPARE_BYTES


@contextmanager
def locked(path):
    """One request at a time touches an unfinished upload, so nothing changes while it is scanned."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("upload_busy", "This upload is still being checked. Try again in a moment.", 409)
        yield stream


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def unsupported():
    fail(
        "file_type",
        "This kind of file is not supported, or the file is damaged. Use a photo (JPEG, PNG, WebP, HEIC), "
        "a video (MP4, MOV, WebM), a recording (MP3, M4A, OGG, WAV) or a PDF, TXT or CSV file.",
        422,
    )


def check_name(filename):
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
    if Path(filename).suffix.lower() not in ENDINGS:
        unsupported()
    return filename


def check_size(size, kind):
    limit = settings.FILE_MAX_MB
    # Recordings are scanned in pieces. Anything else only makes sense to the scanner as a whole.
    if settings.FILE_SCANNER != "off" and kind not in ("video", "audio"):
        limit = min(limit, SCAN_BYTES // MB)
    if not 0 < size <= limit * MB:
        fail("file_size", f"Files must contain between 1 byte and {limit} MB.", 413, {"max_mb": limit})


def sniff(head):
    """The type a file's first bytes show, whatever it is called."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        # Matroska files begin the same way, and browsers cannot play those.
        return "video/webm" if b"webm" in head[:64] else None
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"ID3") or len(head) > 1 and head[0] == 0xFF and head[1] & 0xE6 == 0xE2:
        return "audio/mpeg"
    if head[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip"):
        return "video/quicktime"
    if head[4:8] != b"ftyp":
        return None
    end = min(int.from_bytes(head[:4]), len(head))
    brands = {head[8:12], *(head[i : i + 4] for i in range(16, end - 3, 4))}
    if b"avif" in brands or b"avis" in brands:
        return None
    if brands & {b"heic", b"heix", b"heim", b"heis", b"hevc", b"mif1", b"msf1"}:
        return "image/heic"
    if head[8:12] == b"qt  ":
        return "video/quicktime"
    return "audio/mp4" if head[8:11] in (b"M4A", b"M4B") else "video/mp4"


def inspect_stream(stream, size, filename):
    """The name and type to save, decided by what the file holds. Refuses anything else."""
    filename = check_name(filename)
    ending = Path(filename).suffix.lower()
    named = ENDINGS[ending]
    check_size(size, kind_of(named))
    stream.seek(0)
    mime = sniff(stream.read(4096))
    if named in ("text/plain", "text/csv"):
        if mime:
            unsupported()
        mime = named
        check_text(stream)
    elif {mime, named} <= {"video/mp4", "audio/mp4"}:
        # The same container. Its name says whether there is a picture.
        mime = named
    if mime is None or kind_of(mime) != kind_of(named):
        unsupported()
    if mime in ("image/png", "image/jpeg", "image/webp"):
        stream.seek(0)
        with open_picture(stream) as picture:
            picture.verify()
    if ending not in TYPES[mime]:
        # Phones often convert a photo and keep its old name.
        filename = Path(filename).stem + TYPES[mime][1]
    return filename, mime


def inspect_file(content, filename):
    return inspect_stream(io.BytesIO(content), len(content), filename)


def check_text(stream):
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    stream.seek(0)
    while True:
        block = stream.read(MB)
        try:
            text = decoder.decode(block, final=not block)
        except UnicodeDecodeError:
            fail("file_text", "Text and CSV files must use UTF-8.", 422)
        if any(ord(c) < 32 and c not in "\t\r\n" for c in text):
            fail("file_text", "The text file contains binary data.", 422)
        if not block:
            return


@contextmanager
def open_picture(source):
    with decoding, warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        try:
            with Image.open(source, formats=("PNG", "JPEG", "WEBP", "HEIF")) as picture:
                if picture.width * picture.height > MAX_PIXELS:
                    limit = MAX_PIXELS // 1_000_000
                    fail(
                        "image_size", f"Photos can have at most {limit} million pixels.", 422, {"max": limit}
                    )
                yield picture
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, struct.error):
            unsupported()


def make_previews(source, file_id):
    """Save the copies people look at. They carry no location, camera or other hidden details."""
    with open_picture(source) as picture:
        picture.draft("RGB", (PREVIEWS["view"] * 2,) * 2)
        colours = picture.info.get("icc_profile")
        picture = ImageOps.exif_transpose(picture)
        clear = "A" in picture.getbands() or "transparency" in picture.info
        picture = picture.convert("RGBA" if clear else "RGB")
        for size, longest in sorted(PREVIEWS.items(), key=lambda item: -item[1]):
            picture.thumbnail((longest, longest), Image.Resampling.LANCZOS)
            path = preview_path(file_id, size)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            pending = path.with_name(f".{uuid.uuid4().hex}")
            try:
                # Only the colour profile is passed on, so colours stay right.
                picture.save(pending, "WEBP", quality=82, icc_profile=colours, exif=b"", xmp=b"")
                pending.chmod(0o600)
                pending.replace(path)
            finally:
                pending.unlink(missing_ok=True)


def digest_of(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def scan(stream, size):
    """Refuse a file the scanner does not call clean. Returns False only if the operator turned it off."""
    if settings.FILE_SCANNER == "off":
        return False
    start = 0
    while True:
        scan_piece(stream, start, min(SCAN_BYTES, size - start))
        if start + SCAN_BYTES >= size:
            return True
        # Pieces overlap, so nothing can hide on the line between two.
        start += SCAN_BYTES - SCAN_OVERLAP


def scanner_ready():
    try:
        with socket.create_connection((settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=3) as sock:
            sock.sendall(b"zPING\0")
            return sock.recv(16).startswith(b"PONG")
    except OSError:
        return False


def scan_piece(stream, start, length):
    deadline = time.monotonic() + 60 + length / (2 * MB)

    def wait(sock, longest):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError()
        sock.settimeout(min(longest, left))

    try:
        with socket.create_connection((settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=5) as sock:
            wait(sock, 5)
            sock.sendall(b"zINSTREAM\0")
            stream.seek(start)
            while length > 0:
                chunk = stream.read(min(65536, length))
                if not chunk:
                    raise OSError("The file ended early")
                length -= len(chunk)
                wait(sock, 30)
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(b"\0\0\0\0")
            response = b""
            while b"\0" not in response and len(response) < 1024:
                wait(sock, 120)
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
