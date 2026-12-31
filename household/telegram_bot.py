"""One bounded inbox for webhook and polling; all commands use the trusted kernel."""

import asyncio
import hmac
import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django_bolt import Request

from .agent import ensure_channel, run_turn
from .integrations import set_scope
from .kernel import KernelError, fail, transaction_actor
from .models import (
    Household,
    Member,
    Notification,
    NotificationDelivery,
    TelegramAccount,
    TelegramChat,
    TelegramChatRoute,
    TelegramLinkToken,
    TelegramUpdate,
)
from .observability import bind_actor, log_event
from .telegram_api import queue_identity
from .telegram_auth import (
    consume_token,
    decrypt,
    digest,
    enabled,
    encrypt,
    locked_token,
    new_token,
    rate_budget,
)
from .telegram_client import TelegramError, api_call, app_buttons, download_audio
from .telegram_messages import bot_locale, message
from .workflows import finish


def actor_id(update):
    for kind in ["message", "callback_query", "my_chat_member"]:
        item = update.get(kind)
        if isinstance(item, dict) and isinstance(item.get("from"), dict):
            value = item["from"].get("id")
            return value if type(value) is int and 0 < value < 2**63 else None
    return None


def capture_update(data):
    if (
        not isinstance(data, dict)
        or type(data.get("update_id")) is not int
        or not 0 <= data["update_id"] < 2**63
    ):
        fail("telegram_update", "Invalid Telegram update", 400)
    if len(json.dumps(data).encode()) > 256 * 1024:
        fail("request_too_large", "Telegram update is too large", 413)
    if TelegramUpdate.objects.filter(pk=data["update_id"]).exists():
        return False
    sender = actor_id(data)
    if sender:
        rate_budget("inbound-identity", sender, 60, 60)
    with transaction.atomic():
        # Serialize the global queue bound using a trusted rate row lock.
        from .models import TelegramRate

        guard, _ = TelegramRate.objects.get_or_create(
            key="telegram-inbox-capacity", defaults={"window_start": timezone.now()}
        )
        TelegramRate.objects.select_for_update().get(pk=guard.pk)
        if TelegramUpdate.objects.filter(status__in=["pending", "retry", "processing"]).count() >= 2000:
            fail("telegram_busy", "Telegram processing is busy", 503)
        payload = {
            key: data[key]
            for key in ["update_id", "message", "callback_query", "my_chat_member"]
            if key in data
        }
        _, created = TelegramUpdate.objects.get_or_create(
            update_id=data["update_id"],
            defaults={
                "telegram_id": sender,
                "payload_encrypted": encrypt(payload),
                "actor_context": {
                    "telegram_account_id": TelegramAccount.objects.filter(telegram_id=sender)
                    .values_list("pk", flat=True)
                    .first()
                },
            },
        )
        return created


def identity_reply(
    update, chat_id, sender, key, *, account=None, buttons=None, text=None, purpose="identity"
):
    language = account.language_code if account else ""
    user = account.user if account else None
    return queue_identity(
        sender,
        chat_id,
        text or message(key, user=user, language=language),
        user=user if chat_id == sender else None,
        buttons=buttons,
        purpose=purpose,
        event_key="update:" + str(update.update_id),
    )


@transaction.atomic
def context_actor(update, account):
    if update.actor_context.get("telegram_account_id") != account.pk:
        fail("channel_revoked", "The Telegram connection changed", 409)
    if update.actor_context.get("member_id"):
        info = update.actor_context
        actor = (
            Member.objects.select_related("user", "household")
            .filter(pk=info["member_id"], household_id=info["household_id"], user_id=account.user_id)
            .first()
        )
        if not actor:
            fail("access_changed", "Household access changed", 409)
    else:
        actors = Member.objects.select_related("user", "household").filter(
            user_id=account.user_id, is_active=True, user__is_active=True, household__deleted_at=None
        )
        actor = (
            actors.filter(household_id=account.active_household_id).first() or actors.order_by("pk").first()
        )
        if not actor:
            fail("no_household", "Choose a household first", 403)
    _, current = transaction_actor(actor)
    if update.actor_context.get("member_id") and current.role != update.actor_context["role"]:
        fail("access_changed", "Household access changed", 409)
    update.actor_context = {
        "telegram_account_id": account.pk,
        "household_id": str(current.household_id),
        "member_id": current.pk,
        "role": current.role,
    }
    TelegramUpdate.objects.filter(pk=update.pk, lease=update.lease).update(actor_context=update.actor_context)
    bind_actor(current, source="telegram")
    return current


@transaction.atomic
def queue_reply(update, actor, text, key=None, telegram_account_id=None):
    home, current = transaction_actor(actor)
    ensure_channel(current, telegram_account_id)
    account = TelegramAccount.objects.filter(user_id=current.user_id, dm_chat_id__isnull=False).first()
    if not account or current.role != actor.role:
        fail("access_changed", "Household access changed", 409)
    for index, chunk in enumerate(reply_chunks(text)):
        event_key = key or "reply:" + str(update.pk)
        NotificationDelivery.objects.get_or_create(
            household=home,
            channel="telegram_reply",
            chat_id=account.dm_chat_id,
            event_key=event_key if index == 0 else f"{event_key}:part:{index + 1}",
            defaults={
                "recipient": current,
                "payload": {"role": current.role, "account_id": account.pk},
                "payload_encrypted": encrypt(
                    {
                        "text": chunk,
                        "buttons": app_buttons(f"h_{home.pk}", message("open", locale=home.locale)),
                    }
                ),
            },
        )


def reply_chunks(text):
    """Keep complete replies, including limitations and status, within Telegram's limit.

    A Unicode character uses at most two UTF-16 units. Prefer paragraph/word
    boundaries; 1,800 characters also leaves room for astral emoji on Telegram.
    """
    while text:
        end = min(1800, len(text))
        if end < len(text):
            boundary = max(text.rfind("\n", 0, end), text.rfind(" ", 0, end))
            if boundary > end // 2:
                end = boundary + 1
        yield text[:end]
        text = text[end:]


def agent_reply(result, locale):
    if result.get("question"):
        return result["message"]
    status = message("agent_applied" if result.get("change") else "agent_no_changes", locale=locale)
    return result.get("message", "") + "\n\n" + status


def run_command(update, account, text):
    actor = context_actor(update, account)
    rate_budget("bot-turn", actor.pk, 12, 60)
    result = run_turn(
        actor,
        text,
        "tg:" + str(update.pk),
        locale=bot_locale(account, actor),
        source="telegram",
        telegram_account_id=account.pk,
    )
    queue_reply(
        update, actor, agent_reply(result, bot_locale(account, actor)), telegram_account_id=account.pk
    )


@transaction.atomic
def start_link(update, sender, value):
    initial = TelegramLinkToken.objects.filter(key_hash=digest(value), purpose="link").first()
    if not initial or not initial.user_id:
        fail("telegram_token", "Invalid link", 400)
    user = get_user_model().objects.select_for_update().filter(pk=initial.user_id, is_active=True).first()
    row = locked_token(value, "link")
    if not user or not hmac.compare_digest(
        decrypt(row.payload_encrypted).get("auth_hash", ""), user.get_session_auth_hash()
    ):
        fail("telegram_token", "Expired account link", 400)
    if TelegramAccount.objects.filter(Q(user=user) | Q(telegram_id=sender["id"])).exists():
        fail("telegram_already_linked", "Telegram is already linked", 409)
    account = TelegramAccount.objects.create(
        user=user,
        telegram_id=sender["id"],
        dm_chat_id=sender["id"],
        first_name=str(sender.get("first_name", ""))[:64],
        username=str(sender.get("username", ""))[:32],
        language_code=str(sender.get("language_code", ""))[:12],
    )
    consume_token(row)
    identity_reply(
        update,
        sender["id"],
        sender["id"],
        "linked",
        account=account,
        buttons=app_buttons(label=message("open", user=user)),
    )


def bind_group(update, account, chat, code, runner):
    membership = runner.run(
        api_call(
            "getChatMember",
            {"chat_id": chat["id"], "user_id": int(settings.TELEGRAM_BOT_TOKEN.split(":", 1)[0])},
        )
    )
    if not isinstance(membership, dict) or membership.get("status") not in {
        "member",
        "administrator",
        "creator",
    }:
        fail("forbidden", "The bot must belong to this group", 403)
    with transaction.atomic():
        initial = TelegramLinkToken.objects.filter(key_hash=digest(code.upper()), purpose="bind").first()
        if not initial or initial.user_id != account.user_id or initial.telegram_id != account.telegram_id:
            fail("forbidden", "Only the owner who generated the code may bind this group", 403)
        get_user_model().objects.select_for_update().get(pk=account.user_id)
        home = Household.objects.select_for_update().filter(pk=initial.household_id, deleted_at=None).first()
        actor = (
            Member.objects.filter(
                user_id=account.user_id, household=home, is_active=True, role="owner", user__is_active=True
            ).first()
            if home
            else None
        )
        if not actor:
            fail("forbidden", "Owner authority changed", 403)
        transaction_actor(actor)
        row = locked_token(code.upper(), "bind")
        if TelegramChat.objects.filter(household=home, revoked_at=None).count() >= 10:
            fail("telegram_chat_limit", "A household may connect up to ten groups", 409)
        TelegramChat.objects.update_or_create(
            household=home,
            chat_id=chat["id"],
            defaults={
                "bound_by": actor,
                "kind": chat["type"],
                "title": str(chat.get("title", ""))[:128],
                "revoked_at": None,
            },
        )
        TelegramChatRoute.objects.update_or_create(chat_id=chat["id"], defaults={"household": home})
        consume_token(row)
        identity_reply(update, chat["id"], account.telegram_id, "bound", account=account)


@transaction.atomic
def unbind_group(update, account, chat):
    route = TelegramChatRoute.objects.filter(chat_id=chat["id"]).first()
    if not route:
        return
    home = Household.objects.select_for_update().filter(pk=route.household_id).first()
    if not home:
        return
    actor = Member.objects.filter(
        household=home, user_id=account.user_id, role="owner", is_active=True, user__is_active=True
    ).first()
    if not actor:
        fail("forbidden", "An owner is required", 403)
    transaction_actor(actor)
    TelegramChat.objects.filter(household=home, chat_id=chat["id"], revoked_at=None).update(
        revoked_at=timezone.now()
    )
    TelegramChatRoute.objects.filter(chat_id=chat["id"], household=home).delete()
    identity_reply(update, chat["id"], account.telegram_id, "unbound", account=account)


def voice_review(update, account, audio, runner):
    if not settings.SPEECH_BASE_URL:
        identity_reply(update, account.telegram_id, account.telegram_id, "speech_disabled", account=account)
        return
    if (
        type(audio.get("file_size")) is not int
        or not 0 < audio["file_size"] <= 8 * 1024 * 1024
        or type(audio.get("duration")) is not int
        or not 0 < audio["duration"] <= 120
    ):
        fail("audio_size", "Choose an audio clip within the supported limits", 413)
    file_id = audio.get("file_id")
    if not isinstance(file_id, str) or len(file_id) > 200:
        fail("invalid_audio", "Invalid audio file", 422)
    actor = context_actor(update, account)
    rate_budget("bot-voice", actor.pk, 4, 600)
    from .speech import transcribe_audio

    body = runner.run(download_audio(file_id))
    transcript = runner.run(
        transcribe_audio(
            body,
            audio.get("mime_type", "audio/ogg"),
            locale=bot_locale(account, actor),
        )
    )
    del body
    with transaction.atomic():
        _, current = transaction_actor(actor)
        ensure_channel(current, account.pk)
        if current.role != actor.role:
            fail("access_changed", "Household access changed", 409)
        value, _ = new_token(
            "voice",
            user=account.user,
            telegram_id=account.telegram_id,
            household_id=current.household_id,
            payload={
                "text": transcript["text"],
                "member_id": current.pk,
                "role": current.role,
                "account_id": account.pk,
            },
        )
        identity_reply(
            update,
            account.telegram_id,
            account.telegram_id,
            "transcript",
            account=account,
            text=message("transcript", user=account.user, text=transcript["text"]),
            buttons=[
                [
                    {"text": message("run", user=account.user), "callback_data": "run:" + value},
                    {"text": message("cancel", user=account.user), "callback_data": "cancel:" + value},
                ]
            ],
        )


def answer(callback_id, runner):
    """Stops the button from spinning. The reply itself follows as a message."""
    if isinstance(callback_id, str) and len(callback_id) <= 200:
        try:
            runner.run(api_call("answerCallbackQuery", {"callback_query_id": callback_id}))
        except TelegramError:
            pass


def reminder_done(update, account, note_id, callback_id, runner):
    """The Done button under a reminder. The person, their household and their rights are looked up again."""
    answer(callback_id, runner)
    for home_id in Member.objects.filter(
        user=account.user, is_active=True, household__deleted_at=None
    ).values_list("household_id", flat=True):
        with transaction.atomic():
            set_scope(home_id)
            note = Notification.objects.filter(
                pk=note_id, household_id=home_id, recipient__user=account.user
            ).first()
            if note is None:
                continue
            _, actor = transaction_actor(
                Member.objects.select_related("user", "household").get(pk=note.recipient_id)
            )
            locale = bot_locale(account, actor)
            try:
                with transaction.atomic():
                    done = finish(actor, note.pk, message("reminder_done", locale=locale), "telegram")
                text = message(
                    "reminder_done_next" if done["next"] else "reminder_done_last",
                    locale=locale,
                    title=done["title"],
                    due=(done["next"] or "").replace("T", " ")[:16],
                )
            except KernelError as error:
                if error.code not in {"reminder_moved", "forbidden"}:
                    raise
                text = message(error.code, locale=locale)
            return queue_reply(update, actor, text, telegram_account_id=account.pk)


def callback(update, data, runner):
    sender = data.get("from", {}).get("id")
    chat = data.get("message", {}).get("chat", {})
    value = data.get("data", "")
    if (
        type(sender) is not int
        or chat.get("type") != "private"
        or chat.get("id") != sender
        or not isinstance(value, str)
        or len(value) > 64
    ):
        return
    account = (
        TelegramAccount.objects.select_related("user")
        .filter(telegram_id=sender, user__is_active=True, dm_chat_id=sender)
        .first()
    )
    if not account:
        return
    command, _, token = value.partition(":")
    if command == "done" and token.isdecimal():
        return reminder_done(update, account, int(token), data.get("id"), runner)
    if command not in {"confirm", "run", "cancel"}:
        return
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=account.user_id)
        row = (
            TelegramLinkToken.objects.select_for_update()
            .filter(
                key_hash=digest(token),
                purpose="confirm" if command == "confirm" else "voice",
                user=account.user,
                telegram_id=sender,
            )
            .first()
        )
        if not row or row.expires_at <= timezone.now():
            fail("telegram_token", "This confirmation is unavailable", 400)
        payload = decrypt(row.payload_encrypted) if row.payload_encrypted else {}
        if command == "confirm":
            if row.used_at:
                fail("telegram_token", "This confirmation is already used", 400)
            row.confirmed_at = row.confirmed_at or timezone.now()
            row.save(update_fields=["confirmed_at"])
            identity_reply(update, sender, sender, "confirmed", account=account)
        elif command == "cancel":
            if row.used_at:
                fail("telegram_token", "This confirmation is already used", 400)
            consume_token(row)
            identity_reply(update, sender, sender, "cancelled", account=account)
        else:
            if row.used_at and payload.get("accepted_update") != update.pk:
                fail("telegram_token", "This command is already used", 400)
            if payload.get("account_id") != account.pk:
                fail("channel_revoked", "The Telegram connection changed", 409)
            actor = (
                Member.objects.select_related("user", "household")
                .filter(pk=payload.get("member_id"), household_id=row.household_id, user=account.user)
                .first()
            )
            if not actor:
                fail("access_changed", "Household access changed", 409)
            _, current = transaction_actor(actor)
            if current.role != payload.get("role"):
                fail("access_changed", "Household access changed", 409)
            row.used_at = row.used_at or timezone.now()
            payload["accepted_update"] = update.pk
            row.payload_encrypted = encrypt(payload)
            row.save(update_fields=["used_at", "payload_encrypted"])
    # Answer promptly before model generation; retries do not execute twice.
    answer(data.get("id"), runner)
    if command == "run":
        rate_budget("bot-turn", actor.pk, 12, 60)
        result = run_turn(
            actor,
            payload["text"],
            "tg-voice:" + str(row.pk),
            locale=bot_locale(account, actor),
            source="telegram",
            telegram_account_id=account.pk,
        )
        queue_reply(
            update,
            actor,
            agent_reply(result, bot_locale(account, actor)),
            key="voice-reply:" + str(row.pk),
            telegram_account_id=account.pk,
        )
        TelegramLinkToken.objects.filter(pk=row.pk).update(payload_encrypted="")


def chat_member_change(data):
    chat, status = data.get("chat", {}), data.get("new_chat_member", {}).get("status")
    if status not in {"kicked", "left"}:
        return
    if chat.get("type") == "private":
        TelegramAccount.objects.filter(telegram_id=chat.get("id"), dm_chat_id=chat.get("id")).update(
            dm_chat_id=None
        )
    elif chat.get("type") in {"group", "supergroup"}:
        route = TelegramChatRoute.objects.filter(chat_id=chat.get("id")).first()
        if route:
            with transaction.atomic():
                home = Household.objects.select_for_update().filter(pk=route.household_id).first()
                if home:
                    set_scope(home.pk)
                    TelegramChat.objects.filter(household=home, chat_id=chat["id"]).update(
                        revoked_at=timezone.now()
                    )
                    TelegramChatRoute.objects.filter(chat_id=chat["id"], household=home).delete()


def process_one(update, runner):
    data = decrypt(update.payload_encrypted)
    if "callback_query" in data:
        return callback(update, data["callback_query"], runner)
    if "my_chat_member" in data:
        return chat_member_change(data["my_chat_member"])
    item = data.get("message", {})
    sender, chat = item.get("from", {}), item.get("chat", {})
    if type(sender.get("id")) is not int or type(chat.get("id")) is not int or sender.get("is_bot"):
        return
    account = (
        TelegramAccount.objects.select_related("user")
        .filter(telegram_id=sender["id"], user__is_active=True)
        .first()
    )
    text = item.get("text", "")
    if not isinstance(text, str):
        return
    command = text.split(" ", 1)[0].split("@", 1)[0].lower() if text.startswith("/") else ""
    addressed = text.split(" ", 1)[0].partition("@")[2] if text.startswith("/") else ""
    if addressed and addressed.casefold() != settings.TELEGRAM_BOT_USERNAME.casefold():
        return
    argument = text.partition(" ")[2].strip()
    if chat.get("type") in {"group", "supergroup"}:
        if account and command == "/bind":
            return bind_group(update, account, chat, argument, runner)
        if account and command == "/unbind":
            return unbind_group(update, account, chat)
        return
    if chat.get("type") != "private" or chat["id"] != sender["id"]:
        return
    if command == "/start":
        if argument.startswith("link_"):
            return start_link(update, sender, argument[5:])
        if account:
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=account.user_id)
                TelegramAccount.objects.filter(pk=account.pk).update(dm_chat_id=sender["id"])
            account.dm_chat_id = sender["id"]
        buttons = app_buttons(
            argument if argument.startswith("inv_") else "",
            message("open", user=account.user if account else None),
        )
        return identity_reply(
            update,
            chat["id"],
            sender["id"],
            "welcome" if buttons else "local_only",
            account=account,
            buttons=buttons,
        )
    if not account:
        return identity_reply(update, chat["id"], sender["id"], "link_required", buttons=app_buttons())
    if command == "/help":
        return identity_reply(update, chat["id"], sender["id"], "help", account=account)
    if command in {"/mute", "/unmute"}:
        from .telegram_lifecycle import set_notifications

        set_notifications(account.user, command == "/unmute", telegram_account_id=account.pk)
        return identity_reply(
            update, chat["id"], sender["id"], "muted" if command == "/mute" else "unmuted", account=account
        )
    if command == "/households":
        return identity_reply(
            update,
            chat["id"],
            sender["id"],
            "households",
            account=account,
            purpose="households",
        )
    if command:
        return identity_reply(update, chat["id"], sender["id"], "unknown_command", account=account)
    if "voice" in item or "audio" in item:
        return voice_review(update, account, item.get("voice", item.get("audio")), runner)
    if not text or len(text) > 4000:
        return identity_reply(update, chat["id"], sender["id"], "too_long", account=account)
    return run_command(update, account, text)


def process_updates(limit=10):
    if not enabled():
        return 0
    count = 0
    with asyncio.Runner() as runner:
        for _ in range(min(limit, 100)):
            with transaction.atomic():
                row = (
                    TelegramUpdate.objects.select_for_update(skip_locked=connection.vendor == "postgresql")
                    .filter(status__in=["pending", "retry", "processing"], available_at__lte=timezone.now())
                    .order_by("update_id")
                    .first()
                )
                if not row:
                    break
                row.status, row.lease, row.attempts = "processing", uuid.uuid4(), row.attempts + 1
                row.available_at = timezone.now() + timedelta(minutes=5)
                row.save()
            status, error = "done", ""
            try:
                if row.received_at > timezone.now() - timedelta(days=1):
                    process_one(row, runner)
            except (KernelError, IntegrityError) as exc:
                error = exc.code if isinstance(exc, KernelError) else "telegram_conflict"
                if isinstance(exc, KernelError) and exc.code == "turn_running":
                    status = "retry"
                elif row.telegram_id:
                    account = (
                        TelegramAccount.objects.select_related("user")
                        .filter(telegram_id=row.telegram_id, user__is_active=True, dm_chat_id__isnull=False)
                        .first()
                    )
                    if account:
                        identity_reply(
                            row,
                            account.dm_chat_id,
                            account.telegram_id,
                            "preview_required"
                            if error == "preview_required"
                            else "link_invalid"
                            if "token" in error or "linked" in error
                            else "error",
                            account=account,
                        )
            except Exception:
                status, error = "retry", "telegram_processing_failed"
                log_event("telegram_update_failed", source="telegram", status=503)
            if row.attempts >= 4 and status == "retry":
                status = "failed"
            changes = {
                "status": status,
                "last_error": error[:80],
                "available_at": timezone.now() + timedelta(seconds=min(300, 10 * 2**row.attempts)),
            }
            if status in {"done", "failed"}:
                changes["payload_encrypted"] = ""
            TelegramUpdate.objects.filter(pk=row.pk, lease=row.lease, status="processing").update(**changes)
            count += 1
    return count


def poll_updates():
    if settings.TELEGRAM_MODE != "polling":
        return 0
    last = TelegramUpdate.objects.order_by("-update_id").values_list("update_id", flat=True).first()
    waiting = TelegramUpdate.objects.filter(
        status__in=["pending", "retry"], available_at__lte=timezone.now()
    ).exists()
    with asyncio.Runner() as runner:
        updates = runner.run(
            api_call(
                "getUpdates",
                {
                    "offset": last + 1 if last is not None else 0,
                    "timeout": 0 if waiting else 25,
                    "limit": 100,
                    "allowed_updates": ["message", "callback_query", "my_chat_member"],
                },
            )
        )
    if not isinstance(updates, list) or len(updates) > 100:
        raise TelegramError()
    return sum(capture_update(update) for update in updates)


def register_telegram_bot_routes(api, db_endpoint):
    @api.post("/api/telegram/webhook")
    @csrf_exempt
    @db_endpoint
    def webhook(request: Request):
        if (
            settings.TELEGRAM_MODE != "webhook"
            or not settings.TELEGRAM_WEBHOOK_SECRET
            or not hmac.compare_digest(
                request.META.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", ""), settings.TELEGRAM_WEBHOOK_SECRET
            )
        ):
            fail("forbidden", "Invalid Telegram webhook authentication", 403)
        try:
            data = json.loads(request.body)
        except (ValueError, UnicodeError):
            fail("telegram_update", "Invalid Telegram update", 400)
        capture_update(data)
        return {"ok": True}
