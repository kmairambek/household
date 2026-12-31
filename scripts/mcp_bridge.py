#!/usr/bin/env python3
"""Connect a desktop assistant that starts local programs to a Household server.

It passes each message from standard input to the server's /mcp address and prints the answer.
It needs only Python. Set HOUSEHOLD_API_TOKEN to a token from Connections in the app.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def forward(address, token, line):
    request = urllib.request.Request(
        address,
        data=line.encode(),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.read().decode()
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            if json.loads(body).get("jsonrpc"):
                return body
        except (ValueError, AttributeError):
            pass
        reason = (
            "The token is wrong, expired or revoked"
            if error.code == 401
            else "The household owner has not allowed outside assistants, or this token may only read"
            if error.code == 403
            else f"The server answered {error.code}"
        )
    except OSError:
        reason = "The server could not be reached"
    message = json.loads(line)
    if "id" not in message:
        return ""
    return json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": reason}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8088", help="the address you open in a browser")
    args = parser.parse_args()
    token = os.environ.get("HOUSEHOLD_API_TOKEN", "")
    if not token:
        raise SystemExit("Set HOUSEHOLD_API_TOKEN to a token from Connections")
    for line in sys.stdin:
        if line.strip():
            answer = forward(args.url.rstrip("/") + "/mcp", token, line)
            if answer:
                print(answer.replace("\n", " "), flush=True)


if __name__ == "__main__":
    main()
