"""Bounded Telegram transport; credentials never enter errors or logs."""

import asyncio
import json
import re
from urllib.parse import urlencode, urlparse

import httpx
from django.conf import settings

from .kernel import fail
from .telegram_auth import require_enabled

METHODS = {
    "sendMessage",
    "answerCallbackQuery",
    "getFile",
    "getUpdates",
    "getChatMember",
    "getMe",
    "setWebhook",
    "getWebhookInfo",
    "deleteWebhook",
    "setMyCommands",
    "setChatMenuButton",
}


class TelegramError(Exception):
    def __init__(self, status=None, retry_after=0):
        self.status = status
        self.retry_after = min(3600, max(0, retry_after))
        super().__init__("Telegram service request failed")


async def api_call(method, data=None):
    require_enabled()
    if method not in METHODS:
        raise ValueError("Unsupported Telegram method")
    timeout = 30 if method == "getUpdates" else 12
    try:
        async with (
            asyncio.timeout(timeout),
            httpx.AsyncClient(timeout=timeout - 1, trust_env=False, follow_redirects=False) as client,
        ):
            async with client.stream(
                "POST", f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/{method}", json=data or {}
            ) as response:
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 1024 * 1024:
                        raise TelegramError(response.status_code)
                try:
                    result = json.loads(content)
                except (ValueError, UnicodeError):
                    raise TelegramError(response.status_code) from None
                if (
                    not isinstance(result, dict)
                    or response.status_code != 200
                    or result.get("ok") is not True
                ):
                    parameters = result.get("parameters") if isinstance(result, dict) else None
                    retry = parameters.get("retry_after", 0) if isinstance(parameters, dict) else 0
                    raise TelegramError(response.status_code, retry if type(retry) is int else 0)
                return result.get("result")
    except (httpx.HTTPError, TimeoutError):
        raise TelegramError() from None


async def download_audio(file_id):
    file = await api_call("getFile", {"file_id": file_id})
    if (
        not isinstance(file, dict)
        or type(file.get("file_size")) is not int
        or not 0 < file["file_size"] <= 8 * 1024 * 1024
    ):
        raise TelegramError(413)
    path = file.get("file_path", "")
    if (
        not isinstance(path, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)+", path)
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise TelegramError(400)
    try:
        async with (
            asyncio.timeout(20),
            httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client,
        ):
            async with client.stream(
                "GET", f"https://api.telegram.org/file/bot{settings.TELEGRAM_BOT_TOKEN}/{path}"
            ) as response:
                if response.status_code != 200:
                    raise TelegramError(response.status_code)
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 8 * 1024 * 1024:
                        raise TelegramError(413)
                if not content:
                    raise TelegramError(422)
                return bytes(content)
    except (httpx.HTTPError, TimeoutError):
        raise TelegramError() from None


def app_buttons(start="", label="Open Household", group=False):
    if urlparse(settings.SITE_URL).scheme != "https" or urlparse(settings.SITE_URL).hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        return []
    if group:
        url = f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}"
        if settings.TELEGRAM_APP_NAME:
            url += "/" + settings.TELEGRAM_APP_NAME
        return [[{"text": label, "url": url + ("?" + urlencode({"startapp": start}) if start else "")}]]
    url = settings.SITE_URL.rstrip("/") + "/tg"
    if start:
        url += "?" + urlencode({"startapp": start})
    return [[{"text": label, "web_app": {"url": url}}]]


async def send_message(chat_id, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("text"), str) or not payload["text"]:
        fail("telegram_payload", "Telegram pending data is unavailable", 409)
    buttons = payload.get("buttons", [])
    if not isinstance(buttons, list) or any(not isinstance(row, list) for row in buttons):
        fail("telegram_payload", "Telegram pending data is unavailable", 409)
    data = {
        "chat_id": chat_id,
        "text": str(payload["text"])[:4096],
        "link_preview_options": {"is_disabled": True},
    }
    if payload.get("buttons"):
        data["reply_markup"] = {"inline_keyboard": payload["buttons"]}
    return await api_call("sendMessage", data)
