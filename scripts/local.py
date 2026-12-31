#!/usr/bin/env python3
"""Repeatable local deployment. Credentials remain in an ignored private file."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
LOCAL = ROOT / ".local"
CREDENTIALS = LOCAL / "demo-credentials.json"


def run(*args, capture=False):
    result = subprocess.run(args, cwd=ROOT, check=True, text=True, capture_output=capture)
    return result.stdout if capture else None


def write_private(path, text):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["up", "down", "status"], nargs="?", default="up")
    parser.add_argument(
        "--lan", action="store_true", help="Allow testing from other devices on your trusted local network"
    )
    parser.add_argument(
        "--simulator",
        action="store_true",
        help="Use the simulator without Ollama; add --no-voice to skip the speech model too",
    )
    parser.add_argument(
        "--telegram-polling",
        action="store_true",
        help="Enable bot polling using the Telegram credentials already configured in .env",
    )
    parser.add_argument("--skip-pull", action="store_true", help="Use an already installed Ollama model")
    parser.add_argument("--no-voice", action="store_true", help="Skip the optional local speech model")
    parser.add_argument("--model", default="qwen3:8b", choices=["qwen3:4b", "qwen3:8b"])
    args = parser.parse_args()
    compose = ("docker", "compose", "--profile", "local")
    if args.command in ("down", "status"):
        run(*compose, "down" if args.command == "down" else "ps")
        return
    if not ENV.exists():
        run(sys.executable, "scripts/configure.py", "--local")
    values = dict(
        line.split("=", 1)
        for line in ENV.read_text().splitlines()
        if line and not line.startswith("#") and "=" in line
    )
    if values.get("DJANGO_DEBUG", "").strip().lower() not in {"1", "true", "yes", "on"}:
        raise SystemExit(
            "This installer only changes local debug installations. Use docs/deployment.md for production."
        )
    host = "127.0.0.1"
    if args.lan:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # Route discovery only; UDP connect does not transmit an application packet.
            sock.connect(("192.0.2.1", 80))
            host = sock.getsockname()[0]
    values.update(
        {
            "DJANGO_ALLOWED_HOSTS": f"localhost,127.0.0.1,{host}",
            "CSRF_TRUSTED_ORIGINS": f"http://localhost:8088,http://127.0.0.1:8088,http://{host}:8088",
            "BIND_ADDRESS": "0.0.0.0" if args.lan else "127.0.0.1",
            "HTTP_PORT": "8088",
            "SITE_ADDRESS": ":80",
            "HOUSEHOLD_REGISTRATION": "true",
            "HOUSEHOLD_ALLOW_SIMULATOR": "true",
            "AI_PROVIDER": "mock" if args.simulator else "local",
            "AI_MODEL": args.model,
            "AI_LOCAL_MODELS": "qwen3:4b,qwen3:8b",
            "AI_LOCAL_BASE_URL": "http://host.docker.internal:11434/v1",
            "WEBHOOK_ALLOWED_URLS": "http://webhook-receiver:8090/events",
            "SPEECH_BASE_URL": "" if args.no_voice else "http://speech:8091",
            "SPEECH_MODEL": values.get("SPEECH_MODEL", "base"),
            "ATTACHMENTS_ENABLED": "true",
            "HOUSEHOLD_DEFAULT_TIMEZONE": values.get("HOUSEHOLD_DEFAULT_TIMEZONE", "UTC"),
            "HOUSEHOLD_DEFAULT_CURRENCY": values.get("HOUSEHOLD_DEFAULT_CURRENCY", "USD"),
        }
    )
    if args.telegram_polling:
        if not values.get("TELEGRAM_BOT_TOKEN") or not values.get("TELEGRAM_BOT_USERNAME"):
            raise SystemExit(
                "Set TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME in .env first; see docs/telegram.md."
            )
        values["TELEGRAM_MODE"] = "polling"
    if not args.simulator and not args.skip_pull:
        if not shutil.which("ollama"):
            raise SystemExit("Install and start Ollama, or run with --simulator for offline testing.")
        run("ollama", "pull", args.model)
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    os.chmod(LOCAL, 0o700)
    write_private(ENV, "".join(f"{key}={value}\n" for key, value in values.items()))
    run(*compose, "up", "-d", "clamav")
    if not args.no_voice:
        run(*compose, "up", "--build", "-d", "speech")
    run(*compose, "up", "--build", "-d", "db", "migrate", "api", "worker", "web")
    if not CREDENTIALS.exists():
        result = run(*compose, "exec", "-T", "api", "python", "manage.py", "seed_demo", capture=True)
        credentials = json.loads(result)
        write_private(CREDENTIALS, json.dumps(credentials, indent=2) + "\n")
    credentials = json.loads(CREDENTIALS.read_text())
    values["WEBHOOK_RECEIVER_SECRET"] = credentials["webhook_receiver_secret"]
    write_private(ENV, "".join(f"{key}={value}\n" for key, value in values.items()))
    run(*compose, "up", "-d", "webhook-receiver")
    # Set demo selection to the requested mode without affecting other households.
    run(
        *compose,
        "exec",
        "-T",
        "api",
        "python",
        "manage.py",
        "demo_provider",
        "--provider",
        "mock" if args.simulator else "local",
        "--model",
        args.model,
    )
    lines = ["# Local household test accounts", "", "Open http://127.0.0.1:8088", ""]
    if args.lan:
        lines += [f"Other devices on the same trusted network: http://{host}:8088", ""]
    lines += [
        "These accounts belong to Maple House. Use separate browser profiles or devices.",
        "",
        "| Username | Password | Role |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {u['username']} | {u['password']} | {u['role']} |" for u in credentials["users"]]
    lines += [
        "",
        "Generated locally; do not publish this file. Change passwords in Account settings.",
        "A password change makes the corresponding saved password here stale.",
        "",
        "The owner also belongs to the empty Weekend cabin household for isolation and simulator tests.",
        "Local webhook receiver: http://127.0.0.1:8099/events",
        "",
    ]
    write_private(LOCAL / "LOCAL-ACCESS.md", "\n".join(lines))
    print("Household is running at http://127.0.0.1:8088")
    if args.lan:
        print(f"Trusted-network device URL: http://{host}:8088")
    print(f"Account credentials: {LOCAL / 'LOCAL-ACCESS.md'}")
    print("Existing household data and passwords are preserved on subsequent runs.")


if __name__ == "__main__":
    main()
