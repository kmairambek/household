"""Encryption at rest for small private payloads. The keys come from the installation secret."""

import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def box(purpose):
    key = hashlib.sha256((purpose + "\0" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def seal(purpose, value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return box(purpose).encrypt(raw).decode()


def unseal(purpose, value):
    """The stored value, or None when it is damaged or the installation secret has changed."""
    try:
        return json.loads(box(purpose).decrypt(value.encode()))
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        return None
