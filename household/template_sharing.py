"""Save a part of the household's setup as a file, and add a setup from such a file.

The file holds collections, pages, saved queries and reminders. It never holds entries, people, files, or
anything that says which household it came from. A file from outside is only data: it is checked like every
other change, shown before it is added, and cannot reach what is already there.
"""

import json
import re
from contextlib import contextmanager

from django.db import transaction
from pydantic import Field, ValidationError

from household_sdk.contracts import ChangeRequest, Contract, FieldDef, Key, Label, Query, TypeDef
from household_sdk.templates import FORMAT, TemplateFile

from .kernel import KernelError, describe, execute, fail, transaction_actor
from .localization import match_locale, resolve_locale
from .pages import without_lone_rails
from .queries import query_fields
from .template_build import Household, build, contents, in_language, render
from .template_catalog import earlier, install, outcome, require_template_access
from .workflows import local_today

# What a filter on these compares with is a person, an entry or a file of this household.
PERSONAL = ("member", "record", "file")
LARGEST = 180_000


class ExportInput(Contract):
    label: Label
    description: str = Field(default="", max_length=500)
    icon: str | None = Field(default=None, max_length=40)
    type_keys: list[Key] = Field(default_factory=list, max_length=100)
    page_keys: list[Key] = Field(default_factory=list, max_length=100)
    workflow_keys: list[Key] = Field(default_factory=list, max_length=100)


class ImportInput(Contract):
    file: dict
    name: str = Field(default="", max_length=60)
    with_samples: bool = False
    # Without this nothing is saved: the answer says what would be added.
    confirmed: bool = False
    expected_version: int = Field(default=0, ge=0)
    idempotency_key: str = Field(default="preview-only", min_length=8, max_length=100, pattern=r"^[\w:-]+$")


class Selection:
    """The chosen parts and everything they cannot work without, as this person sees them."""

    def __init__(self, actor):
        self.seen = {(r["kind"], r["key"]): r["body"] for r in describe(actor)["resources"]}
        self.types, self.queries, self.left_out = {}, {}, []

    def body(self, kind, key):
        if (kind, key) not in self.seen:
            fail("not_found", "Resource not found or unavailable", 404)
        return self.seen[kind, key]

    def leave_out(self, where, what):
        if (note := {"where": where, "what": what}) not in self.left_out:
            self.left_out.append(note)

    def add_type(self, key):
        """Collections it points to come along. A removed field does not, and neither does a hidden link."""
        waiting = [key]
        while waiting:
            key = waiting.pop()
            if key in self.types:
                continue
            body = self.body("type", key)
            fields = []
            for field in body["fields"]:
                if field["hidden"]:
                    continue
                if field["type_key"] and ("type", field["type_key"]) not in self.seen:
                    self.leave_out(body["plural"], field["label"])
                    continue
                fields.append(field)
                waiting += [field["type_key"]] if field["type_key"] else []
            self.types[key] = {**body, "fields": fields}

    def fields(self, type_key):
        return {field["key"]: field for field in self.types[type_key]["fields"]}

    def add_query(self, key, where):
        """A saved query without the filters that name somebody or something here. False if it cannot work."""
        if key in self.queries:
            return True
        body = self.body("query", key)
        self.add_type(body["type_key"])
        fields, kept = self.fields(body["type_key"]), []
        for rule in body["where"]:
            field = fields.get(rule["field"])
            if field is None or field["kind"] in PERSONAL and rule["op"] != "is_empty":
                self.leave_out(where, field["label"] if field else rule["field"])
            else:
                kept.append(rule)
        body = {**body, "where": kept}
        if query_fields(Query.model_validate(body)) - fields.keys():
            return False
        self.queries[key] = body
        return True

    def page(self, key):
        body, blocks = self.body("page", key), []
        for block in body["components"]:
            if block["query_key"] and not self.add_query(block["query_key"], block["title"]):
                self.leave_out(body["title"], block["title"])
                continue
            type_key = block["type_key"]
            if block["query_key"]:
                type_key = self.queries[block["query_key"]]["type_key"]
            if type_key:
                self.add_type(type_key)
                fields = [name for name in block["fields"] if name in self.fields(type_key)]
                if block["kind"] == "agenda" and fields[:1] != block["fields"][:1]:
                    self.leave_out(body["title"], block["title"])
                    continue
                block = {**block, "fields": fields}
            blocks.append(block)
        return {**body, "components": without_lone_rails(blocks)}

    def reminder(self, key):
        """A reminder counts from its dates. Without one of them, because it is hidden, it cannot go along."""
        body = self.body("workflow", key)
        self.add_type(body["type_key"])
        needed = {body["date_field"], (body["every"] or {}).get("until_field")} - {None}
        labels = {f["key"]: f["label"] for f in self.body("type", body["type_key"])["fields"]}
        missing = needed - self.fields(body["type_key"]).keys()
        for name in sorted(missing):
            self.leave_out(body["label"], labels.get(name, name))
        return None if missing else body

    def type_operations(self):
        """A collection after the ones it points to. Two that point to each other are put in two steps."""
        waiting, done, result, late = dict(self.types), set(), [], []

        def put(key, body):
            return {
                "op": "schema.put_type",
                "key": key,
                "definition": TypeDef.model_validate(body).model_dump(),
            }

        while waiting:
            ready = [
                key
                for key, body in waiting.items()
                if not {f["type_key"] for f in body["fields"] if f["type_key"]} - done - {key}
            ]
            if ready:
                for key in ready:
                    result.append(put(key, waiting.pop(key)))
                    done.add(key)
                continue
            key, body = next(iter(waiting.items()))
            open_links = {f["key"] for f in body["fields"] if f["type_key"] and f["type_key"] not in done}
            first = [f for f in body["fields"] if f["key"] not in open_links]
            result.append(put(key, {**body, "fields": first}))
            # A field added in a second step has to be optional, as in every collection that exists.
            whole = [
                FieldDef.model_validate(
                    {**f, "required": f["required"] and f["key"] not in open_links}
                ).model_dump()
                for f in body["fields"]
            ]
            late.append(put(key, {**body, "fields": whole}))
            waiting.pop(key)
            done.add(key)
        return result + late


@transaction.atomic
def export_template(actor, data, locale=None):
    home, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    if not data.type_keys + data.page_keys + data.workflow_keys:
        fail("template_empty", "Choose at least one collection, page or reminder", 422)
    chosen = Selection(actor)
    for key in data.type_keys:
        chosen.add_type(key)
    pages = {key: chosen.page(key) for key in dict.fromkeys(data.page_keys)}
    reminders = {
        key: body for key in dict.fromkeys(data.workflow_keys) if (body := chosen.reminder(key)) is not None
    }
    operations = [
        *chosen.type_operations(),
        *(
            {"op": "schema.put_relation", "key": key, **body}
            for (kind, key), body in chosen.seen.items()
            if kind == "relation" and {body["from_type"], body["to_type"]} <= chosen.types.keys()
        ),
        *({"op": "query.save", "key": key, "definition": body} for key, body in chosen.queries.items()),
        *({"op": "ui.put_page", "key": key, "definition": body} for key, body in pages.items()),
        *({"op": "workflow.put", "key": key, "definition": body} for key, body in reminders.items()),
    ]
    name = re.sub(r"[^a-z0-9]+", "_", data.label.lower()).strip("_")[:40]
    try:
        file = TemplateFile(
            format=FORMAT,
            key=name if re.match(r"[a-z]", name) else "template",
            label={locale: data.label},
            description={locale: data.description} if data.description else {},
            icon=data.icon,
            operations=operations,
        )
    except ValidationError:
        fail("template_too_large", "Choose fewer parts for one template", 422)
    saved = file.model_dump(mode="json", exclude_defaults=True)
    if len(json.dumps(saved, ensure_ascii=False).encode()) > LARGEST:
        fail("template_too_large", "Choose fewer parts for one template", 422)
    # Whoever opens this file starts from nothing but the file, so that is what is tried here.
    file = TemplateFile.model_validate(saved)
    attempt(actor, home, file, locale)
    return {
        "filename": f"{file.key}.household.json",
        "file": saved,
        "contents": contents(render(file, locale, local_today(home))),
        "added": [body["plural"] for key, body in chosen.types.items() if key not in data.type_keys],
        "left_out": chosen.left_out,
    }


@contextmanager
def checked_file():
    """What the executor says about a stranger's file means nothing to the person who opened it."""
    try:
        yield
    except KernelError as error:
        if error.code in ("budget_exceeded", "forbidden", "version_conflict", "idempotency_conflict"):
            raise
        fail("template_invalid", "The parts of this template do not fit together", 422)


@checked_file()
def attempt(actor, home, file, locale, with_samples=False, name=""):
    """Add it for real, look at the result, then take it back. Nothing is saved."""
    operations = build(file, Household(actor), locale, local_today(home), with_samples, name)
    point = transaction.savepoint()
    try:
        execute(
            actor,
            ChangeRequest(
                expected_version=home.version,
                idempotency_key="template-preview",
                summary="Template preview",
                operations=operations,
            ),
            source="template",
        )
    finally:
        transaction.savepoint_rollback(point)
        home.refresh_from_db(fields=["version"])
    return operations


def read_file(data):
    kind = data.get("format")
    if isinstance(kind, str) and kind != FORMAT and kind.startswith("household.template."):
        fail("template_newer", "This template was made with a newer version of Household", 422)
    try:
        return TemplateFile.model_validate(data)
    except ValidationError:
        fail("template_unreadable", "This file is not a Household template", 422)


@transaction.atomic
def import_template(actor, data, locale=None):
    home, actor = transaction_actor(actor)
    require_template_access(actor)
    locale = match_locale(locale) or resolve_locale(actor)
    file, name = read_file(data.file), data.name.strip()
    if not data.confirmed:
        parts = attempt(actor, home, file, locale, data.with_samples, name)
        return {
            "label": in_language(file.label, locale),
            "description": in_language(file.description, locale),
            "icon": file.icon,
            "samples": len(file.samples),
            "contents": contents(parts),
        }
    change, scope = earlier(actor, home, data, locale)
    if change:
        return outcome(change)
    with checked_file():
        return install(
            actor,
            home,
            operations=build(file, Household(actor), locale, local_today(home), data.with_samples, name),
            request=data,
            scope=scope,
            locale=locale,
            summary="template_imported",
        )
