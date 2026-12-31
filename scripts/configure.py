#!/usr/bin/env python3
"""Generate local secrets without printing them. Never overwrite an existing .env."""

import argparse
import os
import secrets
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--local", action="store_true", help="HTTP on localhost:8088 for local use only")
args = parser.parse_args()
path = Path(__file__).resolve().parents[1] / ".env"
values = {
    "HOUSEHOLD_VERSION": "local",
    "HOUSEHOLD_AUTO_MIGRATE": "true",
    "TELEGRAM_MODE": "off",
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_BOT_USERNAME": "",
    "TELEGRAM_APP_NAME": "",
    "TELEGRAM_WEBHOOK_SECRET": secrets.token_urlsafe(48),
    "DJANGO_SECRET_KEY": secrets.token_hex(48),
    "POSTGRES_PASSWORD": secrets.token_hex(24),
    "APP_DB_PASSWORD": secrets.token_hex(24),
    "DJANGO_DEBUG": "true" if args.local else "false",
    "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
    "CSRF_TRUSTED_ORIGINS": "http://localhost:8088,http://127.0.0.1:8088"
    if args.local
    else "https://localhost:8448",
    "SITE_ADDRESS": ":80" if args.local else "localhost",
    "HOUSEHOLD_REGISTRATION": "true" if args.local else "false",
    "AI_PROVIDER": "local" if args.local else "disabled",
    "AI_MODEL": "qwen3:8b" if args.local else "",
    "AI_LOCAL_MODELS": "qwen3:4b,qwen3:8b",
    "AI_LOCAL_BASE_URL": "http://host.docker.internal:11434/v1",
    "HOUSEHOLD_ALLOW_SIMULATOR": "true" if args.local else "false",
    "WEBHOOK_ALLOWED_URLS": "http://webhook-receiver:8090/events" if args.local else "",
}
try:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    raise SystemExit(".env already exists; kept it unchanged.") from None
with os.fdopen(descriptor, "w") as file:
    file.write(
        "# Set Telegram token, username and app short name after BotFather setup; never commit this file.\n"
    )
    file.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
print("Created .env with private permissions. Configure the hostname and model before deployment.")
