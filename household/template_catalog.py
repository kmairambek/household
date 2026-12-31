"""Templates: the ones that ship with the app and the ones people bring. Both go through the executor."""

import re
from functools import lru_cache
from pathlib import Path

from django.db import transaction
from django_bolt import Request
from pydantic import Field, model_validator

from household_sdk.contracts import ChangeRequest, Contract, Key, Label
from household_sdk.templates import TemplateFile

from .kernel import digest, execute, fail, receipt, resources, transaction_actor
from .localization import match_locale, resolve_locale
from .models import ChangeSet
from .telegram_messages import message
from .template_build import KINDS, Household, build, in_language
from .workflows import local_today

CATALOG_DIR = Path(__file__).with_name("templates")


class TemplateInput(Contract):
    keys: list[Key] = Field(min_length=1, max_length=30)
    names: dict[Key, Label] = Field(default_factory=dict, max_length=30)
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
        item = TemplateFile.model_validate_json(path.read_text(encoding="utf-8"))
        if item.key != path.stem:
            raise ValueError("A template is named after its file")
        catalog[item.key] = item
    return catalog


def require_template_access(actor):
    if actor.role not in ("owner", "adult"):
        fail("forbidden", "Only adults can apply household templates", 403)


@transaction.atomic
def catalog(actor, locale=None):
    _, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    # A second copy has a number at the end of its key.
    used = {
        (kind, re.sub(r"_\d+$", "", key))
        for kind, key in resources(actor).filter(archived=False).values_list("kind", "key")
    }
    return {
        "items": [
            {
                "key": item.key,
                "icon": item.icon,
                "tags": item.tags,
                "label": in_language(item.label, locale),
                "description": in_language(item.description, locale),
                "applied": any((KINDS[op["op"]], op["key"]) in used for op in item.operations),
            }
            for item in template_files().values()
        ]
    }


def install(actor, home, *, operations, request, scope, locale, summary):
    """One change for everything, which is therefore also one step to undo."""
    prefix, fingerprint = scope
    done = execute(
        actor,
        ChangeRequest.model_validate(
            {
                "expected_version": request.expected_version,
                "idempotency_key": prefix + fingerprint,
                "summary": message(summary, locale=locale),
                "operations": operations,
            }
        ),
        source="template",
    )
    return outcome(ChangeSet.objects.get(household_id=home.id, id=done["id"]))


def outcome(change):
    added = [(item["kind"], item["key"]) for item in change.changes if item["before"] is None]
    return {
        "type_keys": [key for kind, key in added if kind == "type"],
        "page_keys": [key for kind, key in added if kind == "page"],
        "changes": [receipt(change)],
        "version": change.version,
    }


def earlier(actor, home, request, locale):
    """Asking again with the same key gives the same answer. Fresh keys and dates would look like a new request."""
    prefix = "template:" + digest(request.idempotency_key)[:32] + ":"
    fingerprint = digest({"input": request.model_dump(), "locale": locale})[:32]
    change = ChangeSet.objects.filter(household_id=home.id, idempotency_key__startswith=prefix).first()
    if change and (change.actor_id != actor.id or change.idempotency_key != prefix + fingerprint):
        fail("idempotency_conflict", "Idempotency key was already used for a different request", 409)
    return change, (prefix, fingerprint)


@transaction.atomic
def apply_templates(actor, data, locale=None):
    home, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    templates = template_files()
    if any(key not in templates for key in data.keys) or data.names.keys() - set(data.keys):
        fail("template_not_found", "Choose a template from the catalog", 404)
    change, scope = earlier(actor, home, data, locale)
    if change:
        return {"applied_keys": data.keys, **outcome(change)}
    household, today = Household(actor), local_today(home)
    operations = [
        op
        for key in data.keys
        for op in build(
            templates[key], household, locale, today, data.with_samples, data.names.get(key, "").strip()
        )
    ]
    done = install(
        actor,
        home,
        operations=operations,
        request=data,
        scope=scope,
        locale=locale,
        summary="templates_applied",
    )
    return {"applied_keys": data.keys, **done}


def register_template_routes(api, db_endpoint):
    from .api import actor_for
    from .template_sharing import ExportInput, ImportInput, export_template, import_template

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

    @api.post("/api/packs/export")
    @db_endpoint
    def export(request: Request):
        actor = actor_for(request)
        return export_template(
            actor, ExportInput.model_validate_json(request.body), resolve_locale(actor, request=request)
        )

    @api.post("/api/packs/import")
    @db_endpoint
    def bring(request: Request):
        actor = actor_for(request)
        return import_template(
            actor, ImportInput.model_validate_json(request.body), resolve_locale(actor, request=request)
        )
