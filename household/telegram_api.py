"""Telegram identity endpoints; launch tickets never grant household authority."""

import hmac
import secrets
import time
import uuid
from datetime import timedelta
from typing import Literal

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django_bolt import Request
from pydantic import Field

from household_sdk.contracts import Contract

from .accounts import accept_invite, create_household, session_digest, user_for
from .auth_security import clear_budget, client_ip, login_budget, registration_budget
from .kernel import fail
from .lifecycle import AccountProof, account_proof, locked_user
from .models import DeviceSession, Member, TelegramAccount, TelegramLinkToken, TelegramMessage
from .telegram_auth import (
    consume_token,
    decrypt,
    digest,
    encrypt,
    issue_session,
    launch_fingerprint,
    locked_token,
    new_token,
    rate_budget,
    require_enabled,
    telegram_snapshot,
    validate_init_data,
)


class SessionInput(Contract):
    init_data: str = Field(min_length=1, max_length=16384)


class TicketInput(Contract):
    ticket: str = Field(min_length=20, max_length=100)


class LinkInput(TicketInput):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=200)


class JoinInput(TicketInput):
    invite_token: str = Field(min_length=32, max_length=200)
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")


class RegisterInput(TicketInput):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    household_name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    password: str = Field(min_length=12, max_length=200)


class NotificationInput(Contract):
    notifications_enabled: bool


class ConfirmInput(Contract):
    purpose: Literal["account_delete", "household_delete", "household_restore", "password_set"]
    household_id: uuid.UUID | None = None


class TokenInput(Contract):
    token: str = Field(min_length=20, max_length=100)


class RecoveryInput(Contract):
    username: str = Field(min_length=1, max_length=150)


class RecoverVerifyInput(RecoveryInput):
    code: str = Field(pattern=r"^[0-9]{8}$")
    new_password: str = Field(min_length=12, max_length=200)


def valid_password(user, value):
    try:
        validate_password(value, user)
    except ValidationError as exc:
        fail("weak_password", " ".join(exc.messages), 422)


def queue_identity(
    telegram_id, chat_id, text, *, user=None, buttons=None, purpose="identity", event_key=None
):
    return TelegramMessage.objects.get_or_create(
        event_key=event_key or "identity:" + str(uuid.uuid4()),
        defaults={
            "user": user,
            "telegram_id": telegram_id,
            "chat_id": chat_id,
            "purpose": purpose,
            "payload_encrypted": encrypt({"text": text, "buttons": buttons or []}),
            "expires_at": timezone.now() + timedelta(minutes=10),
        },
    )[0]


def link_identity(user, ticket):
    if (
        TelegramAccount.objects.filter(user=user).exists()
        or TelegramAccount.objects.filter(telegram_id=ticket.telegram_id).exists()
    ):
        fail("telegram_already_linked", "This account or Telegram identity is already linked", 409)
    details = decrypt(ticket.payload_encrypted)
    account = TelegramAccount.objects.create(
        user=user,
        telegram_id=ticket.telegram_id,
        first_name=details.get("first_name", ""),
        username=details.get("username", ""),
        language_code=details.get("language_code", ""),
    )
    consume_token(ticket)
    return account


@transaction.atomic
def exchange(request, data):
    info, start = validate_init_data(data.init_data)
    launch_hash = launch_fingerprint(data.init_data)
    if DeviceSession.objects.filter(
        launch_hash=launch_hash, channel="telegram", revoked_at__isnull=False
    ).exists():
        fail("telegram_launch_revoked", "Close and reopen Telegram to start a fresh session", 401)
    # Window reservations are committed by the route before this transaction.
    account = TelegramAccount.objects.select_related("user").filter(telegram_id=info["id"]).first()
    if account:
        get_user_model().objects.select_for_update().get(pk=account.user_id)
        account = TelegramAccount.objects.select_related("user").get(pk=account.pk)
        if not account.user.is_active:
            fail("unauthorized", "This account is unavailable", 401)
        account.last_seen_at = timezone.now()
        account.username, account.first_name, account.language_code = (
            info["username"],
            info["first_name"],
            info["language_code"],
        )
        account.save(update_fields=["last_seen_at", "username", "first_name", "language_code"])
        return {**issue_session(account, launch_hash), "start_param": start}
    ticket, _ = new_token("ticket", telegram_id=info["id"], payload={**info, "launch_hash": launch_hash})
    return {
        "linked": False,
        "ticket": ticket,
        "start_param": start,
        "telegram": {"first_name": info["first_name"], "username": info["username"]},
    }


@transaction.atomic
def complete_link(user, value):
    current = get_user_model().objects.select_for_update().get(pk=user.pk)
    if not current.is_active or not hmac.compare_digest(current.password, user.password):
        fail("invalid_credentials", "Account credentials changed", 401)
    ticket = locked_token(value, "ticket")
    launch_hash = decrypt(ticket.payload_encrypted).get("launch_hash", "")
    return issue_session(link_identity(current, ticket), launch_hash)


@transaction.atomic
def create_linked_user(data, invited):
    ticket = locked_token(data.ticket, "ticket")
    launch_hash = decrypt(ticket.payload_encrypted).get("launch_hash", "")
    if TelegramAccount.objects.filter(telegram_id=ticket.telegram_id).exists():
        fail("telegram_already_linked", "This Telegram identity is already linked", 409)
    user = get_user_model()(username=f"tg_{ticket.telegram_id}", first_name=data.name.strip())
    if invited:
        user.set_unusable_password()
    else:
        valid_password(user, data.password)
        user.set_password(data.password)
    user.save()
    actor = (
        accept_invite(user, data.invite_token)
        if invited
        else create_household(user, data.household_name.strip())
    )
    account = link_identity(user, ticket)
    account.active_household_id = actor.household_id
    account.save(update_fields=["active_household"])
    return issue_session(account, launch_hash)


@transaction.atomic
def confirmation(request, data):
    user = user_for(request)
    get_user_model().objects.select_for_update().get(pk=user.pk)
    account = TelegramAccount.objects.filter(user=user, dm_chat_id__isnull=False).first()
    if not account:
        fail("telegram_dm_required", "Start the linked bot in Telegram to confirm this action", 409)
    if data.purpose.startswith("household_"):
        if (
            not data.household_id
            or not Member.objects.filter(
                user=user, household_id=data.household_id, role="owner", is_active=True
            ).exists()
        ):
            fail("not_found", "Household not found", 404)
    token, row = new_token(
        "confirm",
        user=user,
        telegram_id=account.telegram_id,
        household_id=data.household_id,
        session_hash=session_digest(request) or "",
        payload={"purpose": data.purpose, "auth_hash": user.get_session_auth_hash()},
    )
    from .telegram_messages import message

    queue_identity(
        account.telegram_id,
        account.dm_chat_id,
        message("confirm_" + data.purpose, user=user, language=account.language_code),
        user=user,
        purpose="confirmation",
        buttons=[[{"text": message("confirm", user=user), "callback_data": "confirm:" + token}]],
        event_key="confirmation:" + str(row.pk),
    )
    return {"token": token, "expires_at": row.expires_at.isoformat(), "confirmed": False}


@transaction.atomic
def consume_confirmation(request, user, purpose, value, household_id=None):
    if not value:
        fail("confirmation_required", "Confirm this action in your linked Telegram chat", 403)
    row = locked_token(value, "confirm")
    payload = decrypt(row.payload_encrypted)
    if (
        row.user_id != user.pk
        or not row.confirmed_at
        or row.confirmed_at < timezone.now() - timedelta(minutes=5)
        or not hmac.compare_digest(row.session_hash, session_digest(request) or "")
        or payload.get("purpose") != purpose
        or not hmac.compare_digest(payload.get("auth_hash", ""), user.get_session_auth_hash())
    ):
        fail("confirmation_required", "Confirm this action in your linked Telegram chat", 403)
    if row.household_id and str(row.household_id) != str(household_id):
        fail("confirmation_required", "Confirmation does not match this household", 403)
    consume_token(row)


def recovery_request(request, data):
    require_enabled()
    rate_budget("recover-ip", client_ip(request), 5, 900)
    started = time.monotonic()
    try:
        user = get_user_model().objects.filter(username=data.username, is_active=True).first()
        account = (
            TelegramAccount.objects.filter(user=user, dm_chat_id__isnull=False).first() if user else None
        )
        if account:
            # Repeated requests don't invalidate the code already arriving in DM.
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=user.pk)
                if not TelegramLinkToken.objects.filter(
                    user=user, purpose="recover", used_at=None, expires_at__gt=timezone.now()
                ).exists():
                    code = f"{secrets.randbelow(100_000_000):08d}"
                    _, row = new_token(
                        "recover",
                        value=f"{user.pk}:{code}",
                        user=user,
                        telegram_id=account.telegram_id,
                        payload={"auth_hash": user.get_session_auth_hash()},
                    )
                    from .telegram_messages import message

                    queue_identity(
                        account.telegram_id,
                        account.dm_chat_id,
                        message("recovery_code", user=user, language=account.language_code, code=code),
                        user=user,
                        purpose="recovery",
                        event_key="recover:" + str(row.pk),
                    )
    finally:
        time.sleep(max(0, 0.2 - (time.monotonic() - started)))
    return {"ok": True}


def recovery_verify(request, data):
    require_enabled()
    rate_budget("recover-verify-ip", client_ip(request), 15, 900)
    success = False
    with transaction.atomic():
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(username=data.username, is_active=True)
            .first()
        )
        row = (
            TelegramLinkToken.objects.select_for_update()
            .filter(user=user, purpose="recover", used_at=None, expires_at__gt=timezone.now())
            .order_by("-created_at")
            .first()
            if user
            else None
        )
        if row and row.attempts < 3:
            row.attempts += 1
            row.save(update_fields=["attempts"])
            if hmac.compare_digest(row.key_hash, digest(f"{user.pk}:{data.code}")):
                account = TelegramAccount.objects.filter(
                    user=user, telegram_id=row.telegram_id, dm_chat_id__isnull=False
                ).first()
                payload = decrypt(row.payload_encrypted)
                if account and hmac.compare_digest(
                    payload.get("auth_hash", ""), user.get_session_auth_hash()
                ):
                    valid_password(user, data.new_password)
                    user.set_password(data.new_password)
                    user.save(update_fields=["password"])
                    from .accounts import revoke_device_sessions

                    revoke_device_sessions(user, DeviceSession.objects.filter(user=user))
                    consume_token(row)
                    from .telegram_messages import message

                    queue_identity(
                        account.telegram_id,
                        account.dm_chat_id,
                        message("password_changed", user=user),
                        user=user,
                        event_key="recovered:" + str(row.pk),
                    )
                    success = True
    if not success:
        fail("recovery_code", "Recovery code is invalid, expired or used", 400)
    return {"ok": True}


def register_telegram_routes(api, db_endpoint):
    @api.post("/api/telegram/session")
    @csrf_exempt
    @db_endpoint
    def session(request: Request):
        data = SessionInput.model_validate_json(request.body)
        rate_budget("session-ip", client_ip(request), 10, 60)
        info, _ = validate_init_data(data.init_data)
        rate_budget("session-identity", info["id"], 30, 3600)
        return exchange(request, data)

    @api.post("/api/telegram/link")
    @csrf_exempt
    @db_endpoint
    def link(request: Request):
        require_enabled()
        data = LinkInput.model_validate_json(request.body)
        budget = login_budget(request, data.username)
        rate_budget("link-ip", client_ip(request), 15, 900)
        user = authenticate(username=data.username, password=data.password)
        if not user:
            fail("invalid_credentials", "Username or password is incorrect", 401)
        try:
            result = complete_link(user, data.ticket)
        except IntegrityError:
            fail("telegram_already_linked", "This account or Telegram identity is already linked", 409)
        clear_budget(budget)
        return result

    @api.post("/api/telegram/join")
    @csrf_exempt
    @db_endpoint
    def join(request: Request):
        require_enabled()
        registration_budget(request)
        data = JoinInput.model_validate_json(request.body)
        try:
            return create_linked_user(data, invited=True)
        except IntegrityError:
            fail("telegram_already_linked", "This Telegram identity already has an account", 409)

    @api.post("/api/telegram/register")
    @csrf_exempt
    @db_endpoint
    def register(request: Request):
        require_enabled()
        if not settings.HOUSEHOLD_REGISTRATION:
            fail("registration_closed", "Registration is disabled on this installation", 403)
        registration_budget(request)
        data = RegisterInput.model_validate_json(request.body)
        try:
            return create_linked_user(data, invited=False)
        except IntegrityError:
            fail("telegram_already_linked", "This Telegram identity already has an account", 409)

    @api.post("/api/telegram/link-token")
    @db_endpoint
    def link_token(request: Request):
        require_enabled()
        data = AccountProof.model_validate_json(request.body)
        proof = account_proof(request, data, "telegram_link")
        rate_budget("link-token", proof[0], 3, 600)
        with transaction.atomic():
            user = locked_user(proof)
            if TelegramAccount.objects.filter(user=user).exists():
                fail("telegram_already_linked", "Telegram is already linked", 409)
            value, row = new_token("link", user=user, payload={"auth_hash": user.get_session_auth_hash()})
        return {
            "url": f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start=link_{value}",
            "expires_at": row.expires_at.isoformat(),
        }

    @api.post("/api/telegram/unlink")
    @db_endpoint
    def unlink(request: Request):
        user = user_for(request)
        if not user.has_usable_password():
            fail("password_required", "Set a password before disconnecting Telegram", 409)
        data = AccountProof.model_validate_json(request.body)
        proof = account_proof(request, data, "telegram_unlink")
        with transaction.atomic():
            user = locked_user(proof)
            from .telegram_lifecycle import revoke_telegram

            revoke_telegram(user)
        return {
            "ok": True,
            "signed_out": request.META.get("HTTP_AUTHORIZATION", "").startswith("Bearer hh_tg_"),
        }

    @api.post("/api/telegram/preferences")
    @db_endpoint
    def preferences(request: Request):
        data = NotificationInput.model_validate_json(request.body)
        from .telegram_lifecycle import set_notifications

        if not set_notifications(user_for(request), data.notifications_enabled):
            fail("telegram_not_linked", "Connect Telegram first", 409)
        return telegram_snapshot(request.user)

    @api.post("/api/telegram/confirmation")
    @db_endpoint
    def confirm(request: Request):
        require_enabled()
        user = user_for(request)
        rate_budget("confirmation", user.pk, 3, 600)
        return confirmation(request, ConfirmInput.model_validate_json(request.body))

    @api.post("/api/telegram/confirmation/status")
    @db_endpoint
    @transaction.atomic
    def confirmation_status(request: Request):
        user = user_for(request)
        data = TokenInput.model_validate_json(request.body)
        row = locked_token(data.token, "confirm")
        if row.user_id != user.pk or not hmac.compare_digest(row.session_hash, session_digest(request) or ""):
            fail("not_found", "Confirmation not found", 404)
        return {"confirmed": row.confirmed_at is not None, "expires_at": row.expires_at.isoformat()}

    @api.post("/api/auth/recover/telegram")
    @csrf_exempt
    @db_endpoint
    def recover(request: Request):
        return recovery_request(request, RecoveryInput.model_validate_json(request.body))

    @api.post("/api/auth/recover/verify")
    @csrf_exempt
    @db_endpoint
    def verify(request: Request):
        return recovery_verify(request, RecoverVerifyInput.model_validate_json(request.body))
