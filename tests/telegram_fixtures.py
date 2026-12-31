"""Test-only signing helper; production accepts only Telegram's real HMAC."""

import hashlib
import hmac
import json
from urllib.parse import urlencode

from django.utils import timezone

BOT_TOKEN = "123456789:" + "T" * 40
WEBHOOK_SECRET = "fixture-webhook-" + "x" * 40


def sign_init_data(token=BOT_TOKEN, user=None, start_param="", auth_date=None, **extra):
    data = {
        "user": json.dumps(
            user or {"id": 987654321, "first_name": "Test person", "language_code": "en"},
            separators=(",", ":"),
            ensure_ascii=False,
        ),
        "auth_date": str(auth_date if auth_date is not None else int(timezone.now().timestamp())),
        **extra,
    }
    if start_param:
        data["start_param"] = start_param
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(
        secret, "\n".join(f"{key}={value}" for key, value in sorted(data.items())).encode(), hashlib.sha256
    ).hexdigest()
    return urlencode(data)
