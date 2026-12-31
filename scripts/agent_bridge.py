#!/usr/bin/env python3
"""Apply a typed plan authored by Codex or any external agent via a scoped token."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from household_sdk.client import HouseholdClient
from household_sdk.contracts import ChangeRequest

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("plan", help="JSON file containing summary and operations")
parser.add_argument("--url", default="http://127.0.0.1:8088")
parser.add_argument(
    "--key", default=None, help="Reuse this key with the identical request envelope for retries"
)
args = parser.parse_args()
token = os.environ.get("HOUSEHOLD_API_TOKEN")
if not token:
    raise SystemExit("Set HOUSEHOLD_API_TOKEN to a read/write token from Connections")
with open(args.plan) as file:
    plan = json.load(file)
with HouseholdClient(args.url, token=token) as home:
    # Save the exact envelope before sending. Network retries and process crashes
    # reuse it; a changed household version requires a reviewed fresh plan file.
    envelope = Path(args.plan + ".request.json")
    if envelope.exists():
        saved = json.loads(envelope.read_text())
        candidate = ChangeRequest.model_validate(
            {
                **plan,
                "expected_version": plan.get("expected_version", saved["expected_version"]),
                "idempotency_key": plan.get("idempotency_key", saved["idempotency_key"]),
            }
        )
        if candidate != ChangeRequest.model_validate(saved):
            raise SystemExit(
                "The plan differs from its saved request. Use a new plan filename after reviewing current state."
            )
        if args.key and saved["idempotency_key"] != args.key:
            raise SystemExit("The key differs from the saved request")
        request = ChangeRequest.model_validate(saved)
    else:
        if "expected_version" not in plan:
            plan["expected_version"] = home.describe()["household"]["version"]
        plan.setdefault("idempotency_key", args.key or str(uuid4()))
        request = ChangeRequest.model_validate(plan)
        descriptor = os.open(envelope, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as file:
            file.write(request.model_dump_json(indent=2) + "\n")
    print(json.dumps(home.apply(request), indent=2))
