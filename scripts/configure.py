#!/usr/bin/env python3
"""Write the private .env an installation needs. Never prints a secret, never replaces an existing file."""

import argparse
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGES = "ghcr.io/kmairambek/household"


def hostname(value):
    if not re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value.lower()):
        raise argparse.ArgumentTypeError("Give only the name, for example family.example.com")
    return value.lower()


def keys():
    return {
        "DJANGO_SECRET_KEY": secrets.token_hex(48),
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "APP_DB_PASSWORD": secrets.token_hex(24),
        "TELEGRAM_WEBHOOK_SECRET": secrets.token_urlsafe(48),
    }


def development():
    """For scripts/local.py: open sign-up, plain HTTP on this computer, images built from this folder."""
    return {
        "HOUSEHOLD_VERSION": "local",
        "DJANGO_DEBUG": "true",
        "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
        "CSRF_TRUSTED_ORIGINS": "http://localhost:8088,http://127.0.0.1:8088",
        "SITE_ADDRESS": ":80",
        "HOUSEHOLD_REGISTRATION": "true",
        "AI_PROVIDER": "local",
        "AI_MODEL": "qwen3:8b",
        "HOUSEHOLD_ALLOW_SIMULATOR": "true",
        "WEBHOOK_ALLOWED_URLS": "http://webhook-receiver:8090/events",
    }


def installation(host, small):
    # Read as text, so that the older Python some computers come with is enough.
    version = re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(), re.MULTILINE)[1]
    origin = f"https://{host}" if host else "https://localhost:8448"
    return {
        # The published images of this release. Compose builds them itself if it cannot download them.
        "HOUSEHOLD_IMAGE_PREFIX": IMAGES,
        "HOUSEHOLD_VERSION": version,
        "COMPOSE_PROFILES": "production" if small else "production,voice,attachments",
        "DJANGO_DEBUG": "false",
        "DJANGO_ALLOWED_HOSTS": ",".join([*([host] if host else []), "localhost", "127.0.0.1"]),
        "CSRF_TRUSTED_ORIGINS": origin,
        "SITE_ADDRESS": host or "localhost",
        "WEBAUTHN_RP_ID": host or "localhost",
        "WEBAUTHN_ORIGINS": origin,
        "BIND_ADDRESS": "0.0.0.0" if host else "127.0.0.1",
        "HTTP_PORT": "80" if host else "8088",
        "HTTPS_PORT": "443" if host else "8448",
        # Strangers cannot sign up. The first person uses the setup code from the server's log.
        "HOUSEHOLD_REGISTRATION": "false",
        "HOUSEHOLD_ALLOW_SIMULATOR": "false",
        "ATTACHMENTS_ENABLED": "true",
        "FILE_SCANNER": "off" if small else "clamav",
        "SPEECH_BASE_URL": "" if small else "http://speech:8091",
        "AI_PROVIDER": "disabled",
        "AI_MODEL": "",
    }


def shared():
    return {
        "HOUSEHOLD_AUTO_MIGRATE": "true",
        "AI_LOCAL_MODELS": "qwen3:4b,qwen3:8b",
        "AI_LOCAL_BASE_URL": "http://host.docker.internal:11434/v1",
        "TELEGRAM_MODE": "off",
        "TELEGRAM_BOT_TOKEN": "",
        "TELEGRAM_BOT_USERNAME": "",
        "TELEGRAM_APP_NAME": "",
    }


def main(arguments=None, path=ROOT / ".env"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=hostname, help="The public name of this server; without it, only you")
    parser.add_argument(
        "--small",
        action="store_true",
        help="For 2 GB of memory: no voice messages and no virus check of files",
    )
    parser.add_argument("--local", action="store_true", help="For trying and developing, never for a server")
    args = parser.parse_args(arguments)
    if args.local and (args.host or args.small):
        parser.error("--local stands alone")
    values = {**keys(), **shared(), **(development() if args.local else installation(args.host, args.small))}
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise SystemExit(".env already exists; kept it unchanged.") from None
    with os.fdopen(descriptor, "w") as file:
        file.write("# Private. Never commit this file. .env.example explains every setting.\n")
        file.write("\n".join(f"{key}={value}" for key, value in values.items()) + "\n")
    print("Created .env with private permissions.")
    if args.local:
        return
    if args.small:
        print("Small setup: no voice messages, and nobody checks uploaded files for viruses.")
    print("\nStart the app:\n\n  docker compose up -d\n")
    print(f"Then open {values['WEBAUTHN_ORIGINS']} and enter the setup code from the server's log:\n")
    print("  docker compose logs api")


if __name__ == "__main__":
    main()
