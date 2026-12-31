"""Telegram HMAC validation and cookie-independent, revocable device sessions."""

import base64
import hashlib
import hmac
import json
import math
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.base import SessionBase
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import transaction
from django.utils import timezone
from django.utils.deprecation import MiddlewareMixin

from .kernel import fail
from .models import DeviceSession, Member, TelegramAccount, TelegramLinkToken, TelegramRate

PUBLIC_PATHS = {
    "/api/telegram/session",
    "/api/telegram/link",
    "/api/telegram/join",
    "/api/telegram/register",
    "/api/telegram/webhook",
    "/api/auth/recover/telegram",
    "/api/auth/recover/verify",
}


def enabled():
    return settings.TELEGRAM_MODE != "off"


def require_enabled():
    if not enabled():
        fail("telegram_disabled", "Telegram is disabled on this installation", 503)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def secret_box():
    key = hashlib.sha256(("household.telegram.encrypted.v1\0" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(value):
    return (
        secret_box().encrypt(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).decode()
    )


def decrypt(value):
    try:
        return json.loads(secret_box().decrypt(value.encode()))
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        fail("telegram_payload", "Telegram pending data is unavailable", 409)


def validate_init_data(raw):
    require_enabled()
    if not isinstance(raw, str) or not raw or len(raw.encode()) > 16384:
        fail("telegram_init_data", "Telegram launch data is invalid", 401)
    try:
        pairs = parse_qsl(
            raw, keep_blank_values=True, strict_parsing=True, max_num_fields=30, errors="strict"
        )
        data = dict(pairs)
        if len(pairs) != len(data) or not re.fullmatch(r"[0-9a-f]{64}", data.get("hash", "")):
            raise ValueError()
        check = "\n".join(f"{key}={value}" for key, value in sorted(pairs) if key != "hash")
        secret = hmac.new(b"WebAppData", settings.TELEGRAM_BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, data["hash"]):
            raise ValueError()
        if not re.fullmatch(r"[0-9]{1,12}", data.get("auth_date", "")):
            raise ValueError()
        age = timezone.now().timestamp() - int(data["auth_date"])
        if age < -30 or age > settings.TELEGRAM_INITDATA_MAX_AGE:
            raise ValueError()
        user = json.loads(data["user"])
        if not isinstance(user, dict) or type(user.get("id")) is not int or not 0 < user["id"] < 2**63:
            raise ValueError()
        if user.get("is_bot"):
            raise ValueError()
        for key, size in [("first_name", 64), ("username", 32), ("language_code", 12)]:
            if not isinstance(user.get(key, ""), str) or len(user.get(key, "")) > size:
                raise ValueError()
        start = data.get("start_param", "")
        if start and not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", start):
            raise ValueError()
    except (ValueError, TypeError, KeyError, UnicodeError):
        fail("telegram_init_data", "Telegram launch data is invalid or expired", 401)
    return {key: user.get(key, "") for key in ["id", "first_name", "username", "language_code"]}, start


def launch_fingerprint(raw):
    # Called only after HMAC validation. Ordering or percent-encoding changes do
    # not turn the same signed Telegram launch into a new revocation identity.
    return digest(dict(parse_qsl(raw, keep_blank_values=True))["hash"])


def rate_budget(purpose, identity, limit, seconds):
    now, key = timezone.now(), digest(f"{purpose}\0{identity}")
    retry = 0
    with transaction.atomic():
        row, _ = TelegramRate.objects.get_or_create(key=key, defaults={"window_start": now})
        row = TelegramRate.objects.select_for_update().get(pk=key)
        if row.window_start + timedelta(seconds=seconds) <= now:
            row.window_start, row.count = now, 0
        if row.count >= limit:
            retry = math.ceil((row.window_start + timedelta(seconds=seconds) - now).total_seconds())
        else:
            row.count += 1
            row.save(update_fields=["count", "window_start"])
    if retry:
        fail("rate_limited", "Please wait before trying again", 429, {"retry_after": retry})


def new_token(purpose, *, value=None, payload=None, **fields):
    value = value or secrets.token_urlsafe(24)
    row = TelegramLinkToken.objects.create(
        purpose=purpose,
        key_hash=digest(value),
        expires_at=timezone.now() + timedelta(minutes=10),
        payload_encrypted=encrypt(payload) if payload is not None else "",
        **fields,
    )
    return value, row


def locked_token(value, purpose):
    row = (
        TelegramLinkToken.objects.select_for_update().filter(key_hash=digest(value), purpose=purpose).first()
    )
    if not row or row.used_at or row.expires_at <= timezone.now() or row.attempts >= 5:
        fail("telegram_token", "This Telegram confirmation is invalid, expired or already used", 400)
    return row


def consume_token(row):
    row.used_at, row.payload_encrypted = timezone.now(), ""
    row.save(update_fields=["used_at", "payload_encrypted"])


@transaction.atomic
def issue_session(account, launch_hash=""):
    account.user = get_user_model().objects.select_for_update().get(pk=account.user_id)
    if (
        launch_hash
        and DeviceSession.objects.filter(
            launch_hash=launch_hash, channel="telegram", revoked_at__isnull=False
        ).exists()
    ):
        fail("telegram_launch_revoked", "Close and reopen Telegram to start a fresh session", 401)
    if not account.user.is_active:
        fail("unauthorized", "Sign in to continue", 401)
    if (
        DeviceSession.objects.filter(
            user=account.user, channel="telegram", revoked_at=None, expires_at__gt=timezone.now()
        ).count()
        >= 50
    ):
        fail("session_limit", "Revoke an older Telegram session before connecting another device", 409)
    value = "hh_tg_" + secrets.token_urlsafe(32)
    actor = Member.objects.filter(user=account.user, is_active=True, household__deleted_at=None)
    actor = actor.filter(household_id=account.active_household_id).first() or actor.order_by("pk").first()
    expires = timezone.now() + timedelta(hours=12)
    DeviceSession.objects.create(
        user=account.user,
        key_hash=digest(value),
        channel="telegram",
        label="Telegram Mini App",
        expires_at=expires,
        auth_hash=account.user.get_session_auth_hash(),
        launch_hash=launch_hash,
        session_data={"active_household_id": str(actor.household_id)} if actor else {},
    )
    return {"token": value, "expires_at": expires.isoformat(), "linked": True}


class ChannelSession(SessionBase):
    """No Django cookie keys or auth state enter this device-local session mapping."""

    def load(self):
        device = (
            DeviceSession.objects.filter(
                key_hash=digest(self.session_key),
                channel="telegram",
                revoked_at=None,
                expires_at__gt=timezone.now(),
            ).first()
            if self.session_key
            else None
        )
        return dict(device.session_data) if device else {}

    def save(self, must_create=False):
        if self.session_key:
            data = self.get("active_household_id")
            DeviceSession.objects.filter(
                key_hash=digest(self.session_key),
                channel="telegram",
                revoked_at=None,
                expires_at__gt=timezone.now(),
            ).update(session_data={"active_household_id": data} if data else {})
            device = DeviceSession.objects.filter(
                key_hash=digest(self.session_key), channel="telegram", revoked_at=None
            ).first()
            if (
                device
                and data
                and Member.objects.filter(
                    user_id=device.user_id, household_id=data, is_active=True, household__deleted_at=None
                ).exists()
            ):
                TelegramAccount.objects.filter(user_id=device.user_id).update(active_household_id=data)
        self.modified = False

    def create(self):
        return None

    def exists(self, session_key):
        return False

    def delete(self, session_key=None):
        value = session_key or self.session_key
        if value:
            from .accounts import revoke_device_sessions

            device = (
                DeviceSession.objects.select_related("user")
                .filter(key_hash=digest(value), channel="telegram")
                .first()
            )
            if device:
                revoke_device_sessions(device.user, DeviceSession.objects.filter(pk=device.pk))

    def cycle_key(self):
        # The opaque bearer is returned only by explicit Telegram issuance.
        self.save()


class ChannelSessionMiddleware(SessionMiddleware):
    def process_request(self, request):
        authorization = request.META.get("HTTP_AUTHORIZATION", "")
        if authorization.startswith("Bearer hh_tg_"):
            request.session = ChannelSession(authorization[7:])
        elif request.path in PUBLIC_PATHS:
            request.session = ChannelSession()
        else:
            super().process_request(request)

    def process_response(self, request, response):
        if isinstance(getattr(request, "session", None), ChannelSession):
            if request.session.modified and response.status_code < 500:
                request.session.save()
            return response
        return super().process_response(request, response)


class TelegramCSRFMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if request.META.get("HTTP_AUTHORIZATION", "").startswith("Bearer hh_tg_"):
            request._dont_enforce_csrf_checks = True


def bearer_user(request):
    authorization = request.META.get("HTTP_AUTHORIZATION", "")
    if not re.fullmatch(r"Bearer hh_tg_[A-Za-z0-9_-]{43}", authorization):
        fail("unauthorized", "A valid Telegram session is required", 401)
    require_enabled()
    value = authorization[7:]
    device = (
        DeviceSession.objects.select_related("user")
        .filter(
            key_hash=digest(value),
            channel="telegram",
            revoked_at=None,
            expires_at__gt=timezone.now(),
            user__is_active=True,
        )
        .first()
    )
    if not device or not hmac.compare_digest(device.auth_hash, device.user.get_session_auth_hash()):
        fail("unauthorized", "Your Telegram session expired or was revoked", 401)
    if not TelegramAccount.objects.filter(user=device.user).exists():
        fail("unauthorized", "Telegram is no longer linked to this account", 401)
    if not isinstance(request.session, ChannelSession) or request.session.session_key != value:
        request.session = ChannelSession(value)
    request.user = device.user
    if device.last_seen < timezone.now() - timedelta(minutes=5):
        DeviceSession.objects.filter(pk=device.pk).update(last_seen=timezone.now())
    return device.user


def telegram_snapshot(user):
    account = TelegramAccount.objects.filter(user=user).first()
    return {
        "linked": account is not None,
        "username": account.username if account else "",
        "notifications_enabled": account.notifications_enabled if account else False,
        "dm_ready": bool(account and account.dm_chat_id),
        "bot_username": settings.TELEGRAM_BOT_USERNAME,
    }
