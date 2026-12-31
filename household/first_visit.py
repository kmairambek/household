"""The first person to open a new installation becomes its owner, with a code only its log shows."""

import base64
import hashlib
import hmac
import sys

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection

from .kernel import fail

_said = _greeted = False


def needed():
    """Nobody has an account yet, and strangers may not create one."""
    return not settings.HOUSEHOLD_REGISTRATION and not get_user_model().objects.exists()


def code():
    """Derived from the installation's secret, so nothing is stored. Without any account it is the only key."""
    digest = hmac.new(settings.SECRET_KEY.encode(), b"household first visit", hashlib.sha256).digest()
    text = base64.b32encode(digest).decode()[:12]
    return "-".join(text[n : n + 4] for n in range(0, 12, 4))


def announce():
    """Said once by each server process while the installation has no owner."""
    global _said
    if not _said:
        _said = True
        print(
            f"\nThis installation has no owner yet. Its setup code is {code()}\n", file=sys.stderr, flush=True
        )


def greet():
    """The first time a server process reports that it works, its log tells the owner how to begin."""
    global _greeted
    if not _greeted:
        _greeted = True
        if needed():
            announce()


def check(value):
    given = "".join(letter for letter in (value or "").upper() if letter.isalnum())
    if not hmac.compare_digest(given.encode(), code().replace("-", "").encode()):
        announce()
        fail("setup_code", "This is not the setup code from the server's log", 403)


def claim():
    """Inside the transaction that creates the account: of two people with the code, one becomes the owner."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('household first visit'))")
    if get_user_model().objects.exists():
        fail("registration_closed", "Registration is disabled on this installation", 403)
