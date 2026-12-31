"""Client-scoped, finite authentication backoff; no username-wide lockouts."""

import hashlib
import ipaddress
import math
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .kernel import fail
from .models import LoginThrottle


def client_ip(request):
    # Caddy replaces X-Real-IP; arbitrary forwarding headers are never trusted.
    raw = str(request.META.get("REMOTE_ADDR", "")).strip()
    if not raw:
        raw = str(getattr(request, "client_ip", "") or "")
    try:
        peer = ipaddress.ip_address(raw)
    except ValueError:
        return "unknown"
    trusted = any(peer in ipaddress.ip_network(cidr, strict=False) for cidr in settings.TRUSTED_PROXY_CIDRS)
    if trusted:
        try:
            return str(ipaddress.ip_address(request.META.get("HTTP_X_REAL_IP", "")))
        except ValueError:
            pass
    return str(peer)


def budget_key(request, purpose, identity=""):
    return hashlib.sha256(f"{purpose}\0{identity}\0{client_ip(request)}".encode()).hexdigest()


def reserve_budget(key, free_attempts=5):
    now = timezone.now()
    with transaction.atomic():
        row = None
        while row is None:
            # A successful sign-in from the same place may clear the row between these two steps.
            LoginThrottle.objects.get_or_create(key=key, defaults={"window_start": now})
            row = LoginThrottle.objects.select_for_update().filter(pk=key).first()
        if row.window_start < now - timedelta(minutes=15):
            row.attempts, row.window_start, row.next_allowed_at = 0, now, None
        retry_after = (
            max(0, math.ceil((row.next_allowed_at - now).total_seconds())) if row.next_allowed_at else 0
        )
        if not retry_after:
            row.attempts += 1
            delay = (
                min(60, 2 ** min(6, max(0, row.attempts - free_attempts - 1)))
                if row.attempts > free_attempts
                else 0
            )
            row.next_allowed_at = now + timedelta(seconds=delay) if delay else None
            row.save(update_fields=["attempts", "window_start", "next_allowed_at"])
    if retry_after:
        fail("rate_limited", "Please wait before trying again", 429, params={"retry_after": retry_after})
    return key


def login_budget(request, username):
    return reserve_budget(budget_key(request, "login", username.casefold()))


def registration_budget(request):
    return reserve_budget(budget_key(request, "registration"), free_attempts=10)


def password_budget(request, user):
    from .accounts import session_digest

    # Bound to this authenticated device; unauthenticated username guesses cannot
    # block a household owner from changing their password or managing passkeys.
    identity = f"password:{user.pk}:{session_digest(request)}"
    return reserve_budget(hashlib.sha256(identity.encode()).hexdigest())


def clear_budget(key):
    LoginThrottle.objects.filter(key=key).delete()
