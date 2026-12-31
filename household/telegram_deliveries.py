"""Permission-checked Telegram outboxes and owner-managed family chat bindings."""

import asyncio
import secrets
import uuid
from datetime import datetime, time, timedelta
from itertools import chain
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from django_bolt import Request
from pydantic import Field

from household_sdk.contracts import Contract

from .accounts import require_owner
from .integrations import set_scope
from .kernel import KernelError, transaction_actor
from .models import (
    Household,
    Member,
    Notification,
    NotificationDelivery,
    Resource,
    TelegramAccount,
    TelegramChat,
    TelegramChatRoute,
    TelegramMessage,
)
from .observability import log_event
from .telegram_auth import decrypt, enabled, new_token, rate_budget, require_enabled
from .telegram_client import TelegramError, app_buttons, send_message
from .telegram_messages import bot_locale, message
from .workflows import local_today, reminder_for, repeats


def after_quiet(home, start=22, end=8, now=None):
    now = now or timezone.now()
    local = now.astimezone(ZoneInfo(home.timezone))
    quiet = start != end and (
        start <= local.hour < end if start < end else local.hour >= start or local.hour < end
    )
    if not quiet:
        return now
    day = local.date() + timedelta(days=1 if start > end and local.hour >= start else 0)
    return datetime.combine(day, time(end), ZoneInfo(home.timezone)).astimezone(
        timezone.get_default_timezone()
    )


def reminder_view(note, actor):
    home = actor.household
    record = Resource.objects.filter(
        household=home, kind="record", key=note.record_key, archived=False
    ).first()
    workflow = Resource.objects.filter(
        household=home, kind="workflow", key=note.workflow_key, archived=False, body__enabled=True
    ).first()
    typ = (
        Resource.objects.filter(
            household=home, kind="type", key=record.body["type_key"], archived=False
        ).first()
        if record
        else None
    )
    author = (
        Member.objects.select_related("user", "household")
        .filter(pk=workflow.owner_id, is_active=True, user__is_active=True, role__in=["owner", "adult"])
        .first()
        if workflow
        else None
    )
    found = (
        reminder_for(actor, author, workflow, record, typ, note.occurrence)
        if all([record, workflow, typ, author])
        else None
    )
    if not found:
        return None
    body, field = workflow.body, found["field"]
    # A diary's reminder says what its author called it, so it is only for the people it was meant for.
    named = bool(repeats(body) and repeats(body)["entries"] == "newest")
    title_field = next(field for field in typ.body["fields"] if field["key"] == typ.body["title_field"])
    public = (
        record.body.get("visibility") == "household"
        and typ.body["policy"]["read"] == "household"
        and not typ.body["policy"].get("sealed")
        and title_field.get("read", "household") == "household"
        and not title_field.get("sealed")
        and (field is None or field.get("read", "household") == "household" and not field.get("sealed"))
        and (not named or body["recipients"] == "household")
    )
    return {
        "title": str(found["title"]),
        "public": public,
        "record_key": record.key,
        "due": note.occurrence.replace("T", " ")[:16],
        "action": found["action"],
    }


def reminder_time(home, occurrence):
    """Quiet hours hold back a reminder for a day. One for a chosen hour comes when it was asked for."""
    return timezone.now() if "T" in occurrence else after_quiet(home)


def enqueue_notification(note):
    if not enabled():
        return
    actor = (
        Member.objects.select_related("household", "user")
        .filter(pk=note.recipient_id, is_active=True, user__is_active=True, household__deleted_at=None)
        .first()
    )
    account = (
        TelegramAccount.objects.filter(
            user=actor.user, dm_chat_id__isnull=False, notifications_enabled=True
        ).first()
        if actor
        else None
    )
    if not account:
        return
    NotificationDelivery.objects.get_or_create(
        household_id=note.household_id,
        channel="telegram_dm",
        chat_id=account.dm_chat_id,
        event_key="reminder:" + str(note.pk),
        defaults={
            "notification": note,
            "recipient": actor,
            "available_at": reminder_time(actor.household, note.occurrence),
        },
    )


def enqueue_activity(change):
    if not enabled():
        return
    home = Household.objects.get(pk=change.household_id)
    if home.deleted_at:
        return
    for binding in TelegramChat.objects.filter(household=home, revoked_at=None, post_activity=True):
        NotificationDelivery.objects.get_or_create(
            household=home,
            channel="telegram_activity",
            chat_id=binding.chat_id,
            event_key="change:" + str(change.pk),
            defaults={
                "binding": binding,
                "payload": {
                    "actor_id": change.actor_id,
                    "count": len(change.changes),
                    "version": change.version,
                },
                "available_at": after_quiet(home, binding.quiet_start, binding.quiet_end),
            },
        )


_digest_cursor = None


def enqueue_digests(limit=20):
    global _digest_cursor
    if not enabled():
        return
    homes = Household.objects.filter(deleted_at=None).order_by("pk").values_list("pk", flat=True)
    ids = list(homes[:limit]) if _digest_cursor is None else list(homes.filter(pk__gt=_digest_cursor)[:limit])
    if len(ids) < limit and _digest_cursor is not None:
        ids.extend(homes.filter(pk__lte=_digest_cursor)[: limit - len(ids)])
    for home_id in ids:
        _digest_cursor = home_id
        with transaction.atomic():
            home = Household.objects.select_for_update().filter(pk=home_id, deleted_at=None).first()
            if home is None:
                continue
            set_scope(home.pk)
            local = timezone.now().astimezone(ZoneInfo(home.timezone))
            for binding in TelegramChat.objects.filter(household=home, revoked_at=None, post_reminders=True):
                if local.hour < binding.digest_hour:
                    continue
                NotificationDelivery.objects.get_or_create(
                    household=home,
                    channel="telegram_chat",
                    chat_id=binding.chat_id,
                    event_key=f"digest:{home.pk}:{local.date()}",
                    defaults={
                        "binding": binding,
                        "payload": {"date": local.date().isoformat()},
                        "available_at": after_quiet(home, binding.quiet_start, binding.quiet_end),
                    },
                )


def tenant_payload(row, home):
    if row.recipient_id:
        actor = (
            Member.objects.select_related("user", "household")
            .filter(pk=row.recipient_id, household=home, is_active=True, user__is_active=True)
            .first()
        )
        account = (
            TelegramAccount.objects.filter(user=actor.user, dm_chat_id=row.chat_id).first() if actor else None
        )
        if not account:
            return None
        locale = bot_locale(account, actor)
        if row.channel == "telegram_reply":
            if row.payload.get("role") != actor.role or row.payload.get("account_id") != account.pk:
                return None
            return decrypt(row.payload_encrypted)
        if not account.notifications_enabled or row.notification_id is None:
            return None
        note = Notification.objects.filter(pk=row.notification_id, recipient=actor, household=home).first()
        view = reminder_view(note, actor) if note else None
        if not view:
            return None
        return {
            "text": message("reminder", locale=locale, title=view["title"], due=view["due"]),
            "buttons": [
                *(
                    [[{"text": message("done", locale=locale), "callback_data": f"done:{note.pk}"}]]
                    if view["action"] == "done"
                    else []
                ),
                *app_buttons(f"rec_{home.pk}_{view['record_key']}", message("open", locale=locale)),
            ],
        }
    binding = TelegramChat.objects.filter(
        pk=row.binding_id, household=home, chat_id=row.chat_id, revoked_at=None
    ).first()
    if (
        not binding
        or not Member.objects.filter(
            pk=binding.bound_by_id, household=home, role="owner", is_active=True, user__is_active=True
        ).exists()
    ):
        return None
    locale = home.locale
    if row.channel == "telegram_activity":
        if not binding.post_activity:
            return None
        actor = (
            Member.objects.select_related("user")
            .filter(pk=row.payload.get("actor_id"), household=home)
            .first()
        )
        name = actor.user.first_name if actor and actor.user.is_active else "—"
        text = message(
            "activity",
            locale=locale,
            name=name or "—",
            count=row.payload.get("count", 0),
            version=row.payload.get("version", 0),
        )
    else:
        if not binding.post_reminders or row.payload.get("date") != local_today(home).isoformat():
            return None
        seen, titles, private = set(), [], 0
        notes = (
            Notification.objects.filter(household=home, occurrence__startswith=row.payload["date"])
            .select_related("recipient__user", "recipient__household")
            .order_by("pk")[:2001]
        )
        if len(notes) > 2000:
            return None
        for note in notes:
            identity = (note.workflow_key, note.record_key)
            if identity in seen or not note.recipient.is_active or not note.recipient.user.is_active:
                continue
            view = reminder_view(note, note.recipient)
            if not view:
                continue
            seen.add(identity)
            if view["public"]:
                titles.append(view["title"][:160])
            else:
                private += 1
        lines = titles[:15]
        if len(titles) > 15:
            lines.append("+ " + str(len(titles) - 15))
        if private:
            lines.append(message("private_items", locale=locale, count=private))
        text = (
            message("digest", locale=locale, items="\n".join(lines))
            if lines
            else message("no_due", locale=locale)
        )
    return {"text": text, "buttons": app_buttons(f"h_{home.pk}", message("open", locale=locale), group=True)}


def pace(chat_id):
    rate_budget("telegram-send-chat", chat_id, 1, 1)
    rate_budget("telegram-send-global", "installation", 25, 1)


def finish_failure(row, error):
    row.status = "failed" if row.attempts >= 6 else "retry"
    row.last_error = "telegram_unavailable"
    row.available_at = timezone.now() + timedelta(
        seconds=max(error.retry_after, min(3600, 10 * 2**row.attempts))
    )
    if hasattr(row, "response_status"):
        row.response_status = error.status
    if row.status == "failed":
        row.payload_encrypted = ""
    log_event(
        "delivery_failed",
        source="telegram",
        status=error.status or 503,
        household=str(row.household_id) if hasattr(row, "household_id") else None,
    )


def send_tenant(row_id, home_id, lease, runner):
    with transaction.atomic():
        home = Household.objects.select_for_update().filter(pk=home_id).first()
        if home is None:
            return 0
        set_scope(home.pk)
        row = (
            NotificationDelivery.objects.select_for_update()
            .filter(pk=row_id, lease=lease, status="sending")
            .first()
        )
        if row is None:
            return 0
        if home.deleted_at is None and row.channel != "telegram_reply":
            binding = (
                TelegramChat.objects.filter(pk=row.binding_id, household=home, revoked_at=None).first()
                if row.binding_id
                else None
            )
            available = (
                reminder_time(home, row.notification.occurrence)
                if row.notification_id
                else after_quiet(
                    home, binding.quiet_start if binding else 22, binding.quiet_end if binding else 8
                )
            )
            if available > timezone.now():
                row.status, row.available_at, row.attempts = "retry", available, row.attempts - 1
                row.save()
                return 0
        try:
            payload = tenant_payload(row, home) if home.deleted_at is None else None
        except (KernelError, ValueError, KeyError, TypeError):
            payload = None
        if payload is None:
            row.status, row.last_error, row.payload_encrypted = "cancelled", "access_changed", ""
        else:
            try:
                pace(row.chat_id)
                runner.run(send_message(row.chat_id, payload))
                row.status, row.payload_encrypted, row.response_status = "delivered", "", 200
            except KernelError as exc:
                if exc.code == "rate_limited":
                    row.status, row.attempts = "retry", row.attempts - 1
                    row.available_at = timezone.now() + timedelta(seconds=1)
                else:
                    row.status, row.payload_encrypted, row.last_error = "failed", "", "invalid_payload"
            except TelegramError as exc:
                finish_failure(row, exc)
                if exc.status == 403:
                    row.status, row.payload_encrypted = "cancelled", ""
                    if row.recipient_id:
                        TelegramAccount.objects.filter(
                            user_id=row.recipient.user_id, dm_chat_id=row.chat_id
                        ).update(dm_chat_id=None)
                    else:
                        TelegramChat.objects.filter(pk=row.binding_id).update(revoked_at=timezone.now())
                        TelegramChatRoute.objects.filter(chat_id=row.chat_id, household=home).delete()
        row.save()
        return int(row.status == "delivered")


def send_identity(row_id, lease, runner):
    with transaction.atomic():
        initial = TelegramMessage.objects.filter(pk=row_id).first()
        if not initial:
            return 0
        user = (
            get_user_model().objects.select_for_update().filter(pk=initial.user_id, is_active=True).first()
            if initial.user_id
            else None
        )
        row = (
            TelegramMessage.objects.select_for_update()
            .filter(pk=row_id, lease=lease, status="sending")
            .first()
        )
        if not row:
            return 0
        permitted = row.expires_at > timezone.now() and (
            not row.user_id
            or user
            and TelegramAccount.objects.filter(
                user=user, telegram_id=row.telegram_id, dm_chat_id=row.chat_id
            ).exists()
        )
        if not permitted:
            row.status, row.payload_encrypted = "cancelled", ""
        else:
            try:
                payload = decrypt(row.payload_encrypted)
                if row.purpose == "households" and user:
                    list(Household.objects.select_for_update().filter(member__user=user).order_by("pk"))
                    buttons = []
                    for member in (
                        Member.objects.select_related("household")
                        .filter(user=user, is_active=True, household__deleted_at=None)
                        .order_by("pk")[:50]
                    ):
                        buttons.extend(
                            app_buttons("h_" + str(member.household_id), member.household.name[:64])
                        )
                    payload = {
                        "text": message("households" if buttons else "local_only", user=user),
                        "buttons": buttons,
                    }
                pace(row.chat_id)
                runner.run(send_message(row.chat_id, payload))
                row.status, row.payload_encrypted = "delivered", ""
            except KernelError as exc:
                if exc.code == "rate_limited":
                    row.status, row.attempts = "retry", row.attempts - 1
                    row.available_at = timezone.now() + timedelta(seconds=1)
                else:
                    row.status, row.payload_encrypted, row.last_error = "failed", "", "invalid_payload"
            except TelegramError as exc:
                finish_failure(row, exc)
                if exc.status == 403:
                    row.status, row.payload_encrypted = "cancelled", ""
                    TelegramAccount.objects.filter(user=user, dm_chat_id=row.chat_id).update(dm_chat_id=None)
        row.save()
        return int(row.status == "delivered")


_home_cursor = None


def deliver_telegram(limit=20):
    global _home_cursor
    if not enabled():
        return 0
    delivered, attempts = 0, 0
    ready = Q(status__in=["pending", "retry", "sending"], available_at__lte=timezone.now())
    with asyncio.Runner() as runner:
        for _ in range(min(max(1, limit // 2), 10)):
            with transaction.atomic():
                row = (
                    TelegramMessage.objects.select_for_update(skip_locked=connection.vendor == "postgresql")
                    .filter(ready)
                    .order_by("available_at", "created_at")
                    .first()
                )
                if row is None:
                    break
                row.status, row.lease, row.attempts = "sending", uuid.uuid4(), row.attempts + 1
                row.available_at = timezone.now() + timedelta(minutes=2)
                row.save()
            delivered += send_identity(row.pk, row.lease, runner)
            attempts += 1
        homes = Household.objects.filter(deleted_at=None).order_by("pk").values_list("pk", flat=True)
        ids = (
            homes.iterator()
            if _home_cursor is None
            else chain(
                homes.filter(pk__gt=_home_cursor).iterator(), homes.filter(pk__lte=_home_cursor).iterator()
            )
        )
        for scanned, home_id in enumerate(ids):
            if attempts >= limit or scanned >= 100:
                break
            _home_cursor = home_id
            with transaction.atomic():
                home = Household.objects.select_for_update().filter(pk=home_id, deleted_at=None).first()
                if not home:
                    continue
                set_scope(home_id)
                row = (
                    NotificationDelivery.objects.select_for_update(
                        skip_locked=connection.vendor == "postgresql"
                    )
                    .filter(ready, household=home)
                    .order_by("available_at", "created_at")
                    .first()
                )
                if row is None:
                    continue
                row.status, row.lease, row.attempts = "sending", uuid.uuid4(), row.attempts + 1
                row.available_at = timezone.now() + timedelta(minutes=2)
                row.save()
            delivered += send_tenant(row.pk, home_id, row.lease, runner)
            attempts += 1
    return delivered


class ChatInput(Contract):
    post_reminders: bool
    post_activity: bool
    digest_hour: int = Field(ge=0, le=23)
    quiet_start: int = Field(ge=0, le=23)
    quiet_end: int = Field(ge=0, le=23)


def register_telegram_connection_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/household/telegram")
    @db_endpoint
    @transaction.atomic
    def connection_status(request: Request):
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        return {
            "enabled": enabled(),
            "chats": [
                {
                    "id": str(chat.pk),
                    "title": chat.title,
                    "kind": chat.kind,
                    "post_reminders": chat.post_reminders,
                    "post_activity": chat.post_activity,
                    "digest_hour": chat.digest_hour,
                    "quiet_start": chat.quiet_start,
                    "quiet_end": chat.quiet_end,
                }
                for chat in TelegramChat.objects.filter(household=home, revoked_at=None)
            ],
            "deliveries": [
                {
                    "id": str(row.pk),
                    "channel": row.channel,
                    "status": row.status,
                    "attempts": row.attempts,
                    "created_at": row.created_at.isoformat(),
                    "last_error": row.last_error,
                }
                for row in NotificationDelivery.objects.filter(household=home).order_by("-created_at")[:30]
            ],
        }

    @api.post("/api/household/telegram/bind")
    @db_endpoint
    def bind_code(request: Request):
        require_enabled()
        actor = actor_for(request)
        rate_budget("bind", actor.user_id, 5, 600)
        with transaction.atomic():
            home, actor = transaction_actor(actor)
            require_owner(actor)
            account = TelegramAccount.objects.filter(user=actor.user).first()
            if not account:
                from .kernel import fail

                fail("telegram_not_linked", "Connect your Telegram account first", 409)
            code = secrets.token_hex(4).upper()
            code, row = new_token(
                "bind", value=code, user=actor.user, telegram_id=account.telegram_id, household=home
            )
            return {"code": code, "command": "/bind " + code, "expires_at": row.expires_at.isoformat()}

    @api.post("/api/household/telegram/chats/{chat_id}")
    @db_endpoint
    @transaction.atomic
    def chat_update(request: Request, chat_id: uuid.UUID):
        data = ChatInput.model_validate_json(request.body)
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        if not TelegramChat.objects.filter(pk=chat_id, household=home, revoked_at=None).update(
            **data.model_dump()
        ):
            from .kernel import fail

            fail("not_found", "Telegram chat not found", 404)
        return {"ok": True}

    @api.post("/api/household/telegram/chats/{chat_id}/revoke")
    @db_endpoint
    @transaction.atomic
    def chat_revoke(request: Request, chat_id: uuid.UUID):
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        chat = TelegramChat.objects.filter(pk=chat_id, household=home, revoked_at=None).first()
        if not chat:
            from .kernel import fail

            fail("not_found", "Telegram chat not found", 404)
        chat.revoked_at = timezone.now()
        chat.save(update_fields=["revoked_at"])
        TelegramChatRoute.objects.filter(chat_id=chat.chat_id, household=home).delete()
        return {"ok": True}
