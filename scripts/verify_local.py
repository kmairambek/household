#!/usr/bin/env python3
"""Real-provider acceptance smoke in a new, clearly named local QA household."""

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from household_sdk.client import HouseholdClient
from household_sdk.contracts import ChangeRequest, Query

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--url", default="http://127.0.0.1:8088")
parser.add_argument("--models", default="qwen3:8b")
parser.add_argument("--resume", action="store_true", help="Resume the previous local acceptance household")
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
credentials = json.loads((root / ".local/demo-credentials.json").read_text())
user = credentials["users"][0]
report = (
    json.loads((root / ".local/acceptance.json").read_text())
    if args.resume
    else {"at": datetime.now(timezone.utc).isoformat(), "checks": []}
)
models = args.models.split(",")


def check(name, details):
    report["checks"].append({"name": name, **details})
    print(json.dumps(report["checks"][-1]), flush=True)
    (root / ".local/acceptance.json").write_text(json.dumps(report, indent=2) + "\n")


with HouseholdClient(args.url) as home:
    home.login(user["username"], user["password"])
    if args.resume:
        home._request("POST", "/api/households/switch", {"household_id": report["household_id"]})
    else:
        home._request(
            "POST", "/api/households", {"name": "Local acceptance " + datetime.now().strftime("%m-%d %H:%M")}
        )
    state = home.describe()
    existing_types = [
        r
        for r in state["resources"]
        if r["kind"] == "type" and {"title", "author", "rating"} <= {f["key"] for f in r["body"]["fields"]}
    ]
    has_book = bool(existing_types and home.query(Query(type_key=existing_types[0]["key"]))["total"])
    report["household_id"] = state["household"]["id"]
    check("fresh household", {"resources": len(state["resources"])})
    for index, model in enumerate(models):
        home._request(
            "POST",
            "/api/household/settings",
            {
                "name": state["household"]["name"],
                "cloud_enabled": False,
                "ai_provider": "local",
                "ai_model": model,
            },
        )
        probe = home._request("POST", "/api/agent/probe", {})
        assert probe["ready"], probe
        check("model availability", {"model": model, "ready": True})
        prompts = (
            [
                "Create a reading list with required title, optional author and numeric rating, and a page with a table and entry form."
            ]
            if index == 0 and not state["resources"]
            else []
        )
        if index == 0 and not has_book:
            prompts += ["Add The Hobbit by J.R.R. Tolkien to the existing reading list. Leave rating empty."]
        prompts += ["How many books are in the reading list? Read the actual records before answering."]
        if index == len(models) - 1:
            prompts += [
                "Set the rating of The Hobbit to 5 in the existing reading list. Find its real record key first."
            ]
        for message in prompts:
            started = time.monotonic()
            result = home._request(
                "POST", "/api/agent/turn", {"message": message, "idempotency_key": str(uuid4())}
            )
            if message.startswith("How many"):
                assert result["change"] is None, "A data question must not commit configuration changes"
                assert re.search(r"\b(?:1|one)\b", result["message"], re.IGNORECASE), result
            check(
                "real model turn",
                {
                    "model": model,
                    "seconds": round(time.monotonic() - started, 2),
                    "message": result["message"],
                    "change": result["change"],
                },
            )
    types = [r for r in home.describe()["resources"] if r["kind"] == "type"]
    typ = next(t for t in types if {"title", "author", "rating"} <= {f["key"] for f in t["body"]["fields"]})
    result = home.query(Query(type_key=typ["key"]))
    assert result["total"] == 1, result
    row = result["rows"][0]
    assert row["body"]["data"]["rating"] == 5, row
    check("AI wrote actual record", {"type": typ["key"], "data": row["body"]["data"]})

    # This plan is authored by the local developer agent and passed through the
    # exact interface available to an outside agent; no model impersonation.
    created = home._request(
        "POST",
        "/api/household/tokens",
        {"label": "Acceptance bridge", "scopes": ["read", "write"], "expires_days": 1},
    )
    with HouseholdClient(args.url, token=created["token"]) as external:
        req = ChangeRequest.model_validate(
            {
                "expected_version": external.describe()["household"]["version"],
                "idempotency_key": str(uuid4()),
                "summary": "External agent updated the verified book rating",
                "operations": [{"op": "records.update", "key": row["key"], "data": {"rating": 4}}],
            }
        )
        first = external.apply(req)
        assert external.apply(req) == first
        assert external.query(Query(type_key=typ["key"]))["rows"][0]["body"]["data"]["rating"] == 4
        check("external agent apply and exact replay", {"version": first["version"], "once": True})
        home._request("POST", f"/api/household/tokens/{created['id']}/revoke", {})
        response = external.http.get(
            "/api/integration/v1/state", headers={"Authorization": "Bearer " + created["token"]}
        )
        assert response.status_code == 401
        check("external token revocation", {"status": response.status_code})
    home._request("POST", "/api/households/switch", {"household_id": credentials["household_id"]})
    check("demo household preserved", {"name": home.describe()["household"]["name"]})
