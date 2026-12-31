#!/usr/bin/env python3
"""Start/stop the Mac's authenticated staging model tunnel without exposing keys."""

import argparse
import json
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".local" / "mac-model"
CONFIG = PRIVATE / "gateway.json"
LABELS = ("com.ai-household.model-gateway", "com.ai-household.model-tunnel")


def launch(label, arguments):
    folder = Path.home() / "Library/LaunchAgents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (label + ".plist")
    path.write_bytes(
        plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": arguments,
                "WorkingDirectory": str(ROOT),
                "RunAtLoad": True,
                "KeepAlive": True,
                "ThrottleInterval": 15,
                "StandardOutPath": str(PRIVATE / (label + ".log")),
                "StandardErrorPath": str(PRIVATE / (label + ".error.log")),
            }
        )
    )
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
    result = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], capture_output=True)
    if result.returncode:
        raise SystemExit("Could not start " + label + "; inspect its private log.")


def endpoint():
    with httpx.Client(timeout=3, trust_env=False) as client:
        tunnels = client.get("http://127.0.0.1:4040/api/tunnels").json().get("tunnels", [])
    for item in tunnels:
        if item.get("public_url", "").startswith("https://") and item.get("config", {}).get(
            "addr", ""
        ).endswith("127.0.0.1:11435"):
            return item["public_url"]
    raise ValueError("Model tunnel unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "status", "stop"))
    parser.add_argument("--model", choices=("qwen3:4b", "qwen3:8b"), default="qwen3:4b")
    args = parser.parse_args()
    os.umask(0o077)
    PRIVATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.action == "stop":
        for label in reversed(LABELS):
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        print("Model gateway and tunnel stopped. Ollama was left running.")
        return
    if args.action == "start":
        ngrok = shutil.which("ngrok")
        if not ngrok:
            raise SystemExit("Install and authenticate ngrok first.")
        # Do not disturb a tunnel another project owns on the inspection port.
        try:
            with httpx.Client(timeout=2, trust_env=False) as client:
                existing = client.get("http://127.0.0.1:4040/api/tunnels").json().get("tunnels", [])
            if any(not t.get("config", {}).get("addr", "").endswith("127.0.0.1:11435") for t in existing):
                raise SystemExit(
                    "Another project's ngrok tunnel is running; leave it intact and choose a separate agent configuration."
                )
        except (httpx.HTTPError, ValueError):
            pass
        config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {"token": secrets.token_urlsafe(32)}
        config["models"] = [args.model]
        CONFIG.write_text(json.dumps(config) + "\n")
        os.chmod(CONFIG, 0o600)
        with httpx.Client(timeout=120, trust_env=False) as client:
            metadata = client.post("http://127.0.0.1:11434/api/show", json={"model": args.model})
            metadata.raise_for_status()
            if metadata.json().get("remote_host") or metadata.json().get("remote_model"):
                raise SystemExit("The selected model is not local.")
            warmed = client.post(
                "http://127.0.0.1:11434/api/generate",
                json={"model": args.model, "prompt": "", "keep_alive": "30m"},
            )
            warmed.raise_for_status()
        launch(LABELS[0], [sys.executable, str(ROOT / "scripts/model_gateway.py"), "--config", str(CONFIG)])
        launch(
            LABELS[1],
            [
                ngrok,
                "http",
                "http://127.0.0.1:11435",
                "--inspect=false",
                "--log=stdout",
                "--log-format=json",
                "--log-level=warn",
            ],
        )
        for _ in range(45):
            try:
                endpoint()
                break
            except (httpx.HTTPError, ValueError):
                time.sleep(1)
    try:
        origin = endpoint()
        config = json.loads(CONFIG.read_text())
        with httpx.Client(timeout=10, trust_env=False, follow_redirects=False) as client:
            anonymous = client.get(origin + "/api/tags")
            authenticated = client.get(
                origin + "/api/tags", headers={"Authorization": "Bearer " + config["token"]}
            )
        if anonymous.status_code != 401 or authenticated.status_code != 200:
            raise SystemExit("Tunnel authorization check failed; inspect private logs.")
        (PRIVATE / "endpoint.json").write_text(
            json.dumps({"origin": origin, "model": config["models"][0]}) + "\n"
        )
        print(
            json.dumps(
                {
                    "status": "ready",
                    "origin": origin,
                    "model": config["models"][0],
                    "anonymous_access": "denied",
                    "gateway_config": str(CONFIG),
                }
            )
        )
    except (httpx.HTTPError, ValueError):
        raise SystemExit(
            "Model tunnel is unavailable. Inspect the private logs under .local/mac-model."
        ) from None


if __name__ == "__main__":
    main()
