"""Explicit operator setup; ordinary API requests never configure the bot."""

import asyncio
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from household.kernel import KernelError
from household.telegram_client import TelegramError, api_call, app_buttons
from household.telegram_messages import message

COMMANDS = ("start", "households", "help", "mute", "unmute", "bind", "unbind")


class Command(BaseCommand):
    help = "Configure or check this installation's Telegram bot without printing credentials."

    def add_arguments(self, parser):
        actions = parser.add_mutually_exclusive_group()
        actions.add_argument("--check", action="store_true", help="Read bot and webhook status only")
        actions.add_argument("--delete", action="store_true", help="Remove the webhook before local polling")
        parser.add_argument(
            "--drop-pending", action="store_true", help="Explicitly discard queued Telegram updates at setup"
        )

    def handle(self, *args, **options):
        if settings.TELEGRAM_MODE == "off":
            raise CommandError("Configure TELEGRAM_MODE and the bot identity before running Telegram setup.")
        if options["check"] and options["drop_pending"]:
            raise CommandError("--check is read-only and cannot discard pending updates.")
        try:
            result = asyncio.run(self.configure(options))
        except (TelegramError, KernelError, ValueError, TypeError):
            raise CommandError(
                "Telegram setup failed. Check the configured token, network and bot settings privately."
            ) from None
        self.stdout.write(json.dumps(result, ensure_ascii=False))
        if options["check"] and not result["webhook_matches"]:
            raise CommandError(
                "Webhook does not match this mode/hostname. Run setup or --delete as intended."
            )

    async def configure(self, options):
        bot = await api_call("getMe")
        if (
            not isinstance(bot, dict)
            or bot.get("is_bot") is not True
            or bot.get("username", "").lower() != settings.TELEGRAM_BOT_USERNAME.lower()
            or bot.get("id") != int(settings.TELEGRAM_BOT_TOKEN.split(":", 1)[0])
        ):
            raise CommandError("The token and TELEGRAM_BOT_USERNAME do not identify the same bot.")
        if not options["delete"] and bot.get("can_read_all_group_messages"):
            raise CommandError("Enable group privacy in BotFather with /setprivacy before using this bot.")
        if not options["delete"] and bot.get("can_join_groups") is False:
            raise CommandError("Allow the bot to join groups in BotFather before configuring Household.")
        info = await api_call("getWebhookInfo")
        if not isinstance(info, dict) or not isinstance(info.get("url"), str):
            raise TelegramError()
        app_url = settings.SITE_URL.rstrip("/") + "/tg"
        expected = settings.SITE_URL.rstrip("/") + "/api/telegram/webhook"
        if options["check"]:
            pending = info.get("pending_update_count", 0)
            error_date = info.get("last_error_date")
            return {
                "mode": settings.TELEGRAM_MODE,
                "bot_username": settings.TELEGRAM_BOT_USERNAME,
                "mini_app_url": app_url if app_buttons() else None,
                "webhook_matches": info["url"] == (expected if settings.TELEGRAM_MODE == "webhook" else ""),
                "pending_updates": pending if type(pending) is int and pending >= 0 else None,
                "last_error_at": error_date if type(error_date) is int and error_date > 0 else None,
                "has_delivery_error": type(error_date) is int and error_date > 0,
            }
        if options["delete"] or settings.TELEGRAM_MODE == "polling":
            await api_call("deleteWebhook", {"drop_pending_updates": options["drop_pending"]})
            action = "webhook_deleted"
        else:
            await api_call(
                "setWebhook",
                {
                    "url": expected,
                    "secret_token": settings.TELEGRAM_WEBHOOK_SECRET,
                    "allowed_updates": ["message", "callback_query", "my_chat_member"],
                    "drop_pending_updates": options["drop_pending"],
                },
            )
            action = "webhook_configured"
        if not options["delete"]:
            # The empty code is Telegram's default for every other language.
            languages = dict.fromkeys(locale.split("-")[0] for locale in settings.HOUSEHOLD_LOCALES)
            for language in ("", *languages):
                await api_call(
                    "setMyCommands",
                    {
                        "language_code": language,
                        "commands": [
                            {
                                "command": key,
                                "description": message("command_" + key, locale=language or "en"),
                            }
                            for key in COMMANDS
                        ],
                    },
                )
            buttons = app_buttons()
            menu = (
                {
                    "type": "web_app",
                    "text": message("command_start", locale="en"),
                    "web_app": {"url": app_url},
                }
                if buttons
                else {"type": "commands"}
            )
            await api_call("setChatMenuButton", {"menu_button": menu})
        return {
            "status": action,
            "bot_username": settings.TELEGRAM_BOT_USERNAME,
            "mini_app_url": app_url if app_buttons() else None,
            "pending_updates_dropped": options["drop_pending"],
        }
