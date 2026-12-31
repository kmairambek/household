"""Local integration example: verify signatures and deduplicate deliveries."""

import hashlib
import hmac
import json
import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATABASE = "/data/events.sqlite3"
SECRET = os.environ.get("WEBHOOK_RECEIVER_SECRET", "")
with sqlite3.connect(DATABASE) as db:
    db.execute("CREATE TABLE IF NOT EXISTS deliveries (id TEXT PRIMARY KEY, received REAL, payload TEXT)")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self.respond(200, {"status": "ok", "signature_configured": bool(SECRET)})
        if self.path != "/events":
            return self.respond(404, {"error": "not_found"})
        with sqlite3.connect(DATABASE) as db:
            rows = db.execute(
                "SELECT id, received, payload FROM deliveries ORDER BY received DESC LIMIT 30"
            ).fetchall()
        return self.respond(
            200, {"items": [{"id": r[0], "received_at": r[1], "event": json.loads(r[2])} for r in rows]}
        )

    def do_POST(self):
        if self.path != "/events":
            return self.respond(404, {"error": "not_found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 262144:
                return self.respond(413, {"error": "invalid_length"})
            body = self.rfile.read(length)
            parts = dict(p.split("=", 1) for p in self.headers.get("X-Household-Signature", "").split(","))
            expected = hmac.new(
                SECRET.encode(), parts["t"].encode() + b"." + body, hashlib.sha256
            ).hexdigest()
            if (
                not SECRET
                or abs(time.time() - int(parts["t"])) > 300
                or not hmac.compare_digest(parts["v1"], expected)
            ):
                return self.respond(401, {"error": "invalid_signature"})
            payload = json.loads(body)
            delivery_id = payload["delivery_id"]
            if delivery_id != self.headers.get("X-Household-Delivery"):
                return self.respond(400, {"error": "invalid_delivery"})
            with sqlite3.connect(DATABASE) as db:
                db.execute(
                    "INSERT OR IGNORE INTO deliveries VALUES (?, ?, ?)",
                    (delivery_id, time.time(), body.decode()),
                )
            return self.respond(200, {"accepted": True, "delivery_id": delivery_id})
        except (ValueError, KeyError, TypeError):
            return self.respond(400, {"error": "invalid_payload"})


ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
