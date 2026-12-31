"""Versioned, trusted JSON templates applied exclusively through the executor."""

import copy
import json
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import transaction
from django_bolt import Request
from pydantic import Field, model_validator

from household_sdk.contracts import ChangeRequest, Contract, Key

from .kernel import digest, execute, fail, resources, transaction_actor
from .localization import match_locale, resolve_locale
from .models import ChangeSet
from .telegram_messages import message
from .workflows import local_today

CATALOG_DIR = Path(__file__).with_name("templates")
PUT_KINDS = {
    "schema.put_type": "type",
    "schema.put_relation": "relation",
    "ui.put_page": "page",
    "query.save": "query",
    "workflow.put": "workflow",
    "records.create": "record",
    "records.link": "edge",
}


class TemplateInput(Contract):
    keys: list[Key] = Field(min_length=1, max_length=9)
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_:-]+$")
    with_samples: bool = False

    @model_validator(mode="after")
    def unique_keys(self):
        if len(self.keys) != len(set(self.keys)):
            raise ValueError("Choose each template once")
        return self


@lru_cache(maxsize=1)
def template_files():
    catalog = {}
    for path in sorted(CATALOG_DIR.glob("*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if item["key"] != path.stem or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", item["key"]):
            raise ValueError("Invalid trusted template key")
        catalog[item["key"]] = item
    return catalog


def localized(value, locale):
    return value.get(locale) or value["en"]


def render_template(item, locale, today, with_samples=False):
    strings = {**item["strings"]["en"], **item["strings"].get(locale, {})}

    def resolve(value):
        if isinstance(value, dict):
            return {key: resolve(part) for key, part in value.items()}
        if isinstance(value, list):
            return [resolve(part) for part in value]
        if isinstance(value, str) and value.startswith("$t:"):
            return strings[value[3:]]
        if isinstance(value, str) and value.startswith("$date:"):
            match = re.fullmatch(r"\$date:today([+-]\d{1,3})", value)
            if not match or abs(int(match[1])) > 365:
                raise ValueError("Invalid template relative date")
            return (today + timedelta(days=int(match[1]))).isoformat()
        return value

    operations = resolve(copy.deepcopy(item["operations"] + (item["samples"] if with_samples else [])))
    # These files can provision declarative spaces and optional sample rows only.
    # They never update existing records, attach blobs or change household settings.
    if any(op["op"] not in PUT_KINDS for op in operations):
        raise ValueError("Unsupported trusted template operation")
    return operations


def keys_for(items, kind):
    operation = "schema.put_type" if kind == "type" else "ui.put_page"
    return [op["key"] for item in items for op in item["operations"] if op["op"] == operation]


def require_template_access(actor):
    if actor.role not in ("owner", "adult"):
        fail("forbidden", "Only adults can apply household templates", 403)


@transaction.atomic
def catalog(actor, locale=None):
    _, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    occupied = set(resources(actor).values_list("kind", "key"))
    return {
        "items": [
            {
                "key": item["key"],
                "icon": item["icon"],
                "tags": item["tags"],
                "label": localized(item["label"], locale),
                "description": localized(item["description"], locale),
                "applied": any((PUT_KINDS[op["op"]], op["key"]) in occupied for op in item["operations"]),
                "type_keys": keys_for([item], "type"),
                "page_keys": keys_for([item], "page"),
            }
            for item in template_files().values()
        ]
    }


@transaction.atomic
def apply_templates(actor, data, locale=None):
    home, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    templates = template_files()
    if any(key not in templates for key in data.keys):
        fail("template_not_found", "Choose a template from the catalog", 404)
    selected = [templates[key] for key in data.keys]
    # The whole input fingerprint is in every batch identity: changing a later
    # template cannot reuse an earlier successful batch, even if the first 40 ops
    # happen to be identical. The household lock serializes retries and writers.
    prefix = "template:" + digest(data.idempotency_key)[:32] + ":"
    fingerprint = digest({"input": data.model_dump(), "locale": locale})[:32]
    previous = list(
        ChangeSet.objects.filter(household_id=home.id, idempotency_key__startswith=prefix).order_by("version")
    )
    if previous and any(
        change.actor_id != actor.id or not change.idempotency_key.startswith(prefix + fingerprint + ":")
        for change in previous
    ):
        fail("idempotency_conflict", "Idempotency key was already used for a different request", 409)
    # A retry after midnight retains the original relative sample dates.
    today = (
        previous[0].created_at.astimezone(ZoneInfo(home.timezone)).date() if previous else local_today(home)
    )
    operations = [op for item in selected for op in render_template(item, locale, today, data.with_samples)]
    targets = [(PUT_KINDS[op["op"]], op["key"]) for op in operations]
    if len(targets) != len(set(targets)):
        fail("template_conflict", "Selected templates share existing resource keys", 409)
    if not previous:
        occupied = set(resources(actor).values_list("kind", "key"))
        if occupied.intersection(targets):
            fail(
                "template_conflict",
                "A selected space or sample already exists. Choose another template.",
                409,
            )
    requests = [
        ChangeRequest.model_validate(
            {
                "expected_version": data.expected_version + start // 40,
                "idempotency_key": f"{prefix}{fingerprint}:{start // 40}",
                "summary": message("templates_applied", locale=locale),
                "operations": operations[start : start + 40],
            }
        )
        for start in range(0, len(operations), 40)
    ]
    if previous and {change.idempotency_key for change in previous} != {
        req.idempotency_key for req in requests
    }:
        fail("idempotency_conflict", "The template catalog changed since this request", 409)
    receipts = [execute(actor, req, source="template") for req in requests]
    return {
        "applied_keys": data.keys,
        "type_keys": keys_for(selected, "type"),
        "page_keys": keys_for(selected, "page"),
        "changes": receipts,
        "version": receipts[-1]["version"],
    }


def register_template_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/templates")
    @db_endpoint
    def templates(request: Request):
        actor = actor_for(request)
        return catalog(actor, resolve_locale(actor, request=request))

    @api.post("/api/templates/apply")
    @db_endpoint
    def apply(request: Request):
        actor = actor_for(request)
        return apply_templates(
            actor, TemplateInput.model_validate_json(request.body), resolve_locale(actor, request=request)
        )
