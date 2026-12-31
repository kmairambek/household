#!/usr/bin/env python3
"""Authenticated, bounded Ollama gateway for a private staging tunnel.

Only this loopback service is exposed through ngrok. Ollama stays on loopback,
and model management, arbitrary upstreams and request-body logging are unavailable.
"""

import argparse
import hmac
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

LIMIT = 262144
OLLAMA = "http://127.0.0.1:11434"


def chat_payload(data, models):
    if not isinstance(data, dict) or data.get("model") not in models:
        raise ValueError("Model not allowed")
    messages = data.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 128:
        raise ValueError("Invalid messages")
    clean = []
    for message in messages:
        if (
            not isinstance(message, dict)
            or message.get("role") not in ("system", "user", "assistant", "tool")
            or not isinstance(message.get("content"), str)
        ):
            raise ValueError("Invalid message")
        clean.append({"role": message["role"], "content": message["content"]})
    schema = data.get("format", "json")
    if schema != "json" and not isinstance(schema, dict):
        raise ValueError("Invalid response format")
    return {
        "model": data["model"],
        "messages": clean,
        "format": schema,
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 4096},
    }


class Gateway(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, address, token, models):
        super().__init__(address, Handler)
        self.token = token
        self.models = models
        self.slots = threading.BoundedSemaphore(4)
        self.inference = threading.BoundedSemaphore(1)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Never dump exception/request details into a launch-agent log.
        pass


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_args):
        pass

    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def upstream(self, method, path, data=None):
        deadline = time.monotonic() + 140
        with httpx.Client(
            timeout=httpx.Timeout(140, connect=3), trust_env=False, follow_redirects=False
        ) as client:
            with client.stream(method, OLLAMA + path, json=data) as response:
                response.raise_for_status()
                chunks, length = [], 0
                for chunk in response.iter_bytes():
                    length += len(chunk)
                    if length > LIMIT or time.monotonic() > deadline:
                        raise ValueError("Upstream budget exceeded")
                    chunks.append(chunk)
        return json.loads(b"".join(chunks))

    def local_metadata(self, model):
        if model not in self.server.models:
            raise ValueError("Model not allowed")
        value = self.upstream("POST", "/api/show", {"model": model})
        if value.get("remote_host") or value.get("remote_model"):
            raise ValueError("Cloud-backed model denied")
        return {k: value[k] for k in ("details", "capabilities") if k in value}

    def serve(self):
        supplied = self.headers.get("Authorization", "")
        expected = "Bearer " + self.server.token
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            self.reply(401, {"error": "Unauthorized"})
            return
        if (self.command, self.path) not in {
            ("GET", "/api/tags"),
            ("POST", "/api/show"),
            ("POST", "/api/chat"),
        }:
            self.reply(404, {"error": "Not found"})
            return
        try:
            data = None
            if self.command == "POST":
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= LIMIT or self.headers.get("Transfer-Encoding"):
                    self.reply(413, {"error": "Request exceeds budget"})
                    return
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Invalid request")
            if self.path == "/api/tags":
                value = self.upstream("GET", self.path)
                self.reply(
                    200,
                    {"models": [m for m in value.get("models", []) if m.get("name") in self.server.models]},
                )
            elif self.path == "/api/show":
                self.reply(200, self.local_metadata(data.get("model")))
            else:
                payload = chat_payload(data, self.server.models)
                if not self.server.inference.acquire(blocking=False):
                    self.reply(429, {"error": "Model is busy; retry shortly"})
                    return
                try:
                    self.local_metadata(payload["model"])
                    self.reply(200, self.upstream("POST", "/api/chat", payload))
                finally:
                    self.server.inference.release()
        except (ValueError, TypeError, KeyError, httpx.HTTPError, socket.timeout):
            self.reply(502, {"error": "Local model request could not complete"})

    do_GET = serve
    do_POST = serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    if args.config.stat().st_mode & 0o077:
        raise SystemExit("Gateway config must be private (chmod 600)")
    config = json.loads(args.config.read_text())
    token, models = config.get("token", ""), config.get("models", [])
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise SystemExit("Configure a random gateway token")
    if not models or any(not isinstance(m, str) or "cloud" in m.lower() for m in models):
        raise SystemExit("Allow only installed local models")
    Gateway(("127.0.0.1", 11435), token, models).serve_forever()


if __name__ == "__main__":
    main()
