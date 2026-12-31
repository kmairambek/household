"""Bounded CSV and search interfaces, using the same record permissions/executor."""

import csv
import hashlib
import io
import math

from django.db import transaction
from django_bolt import Request
from pydantic import Field

from household_sdk.contracts import Contract, Key

from .configuration import archived_items
from .kernel import (
    MOST_ROWS,
    BulkCreate,
    execute,
    fail,
    field_visible,
    get_resource,
    readable,
    require_read,
    resources,
    serialize,
    transaction_actor,
)
from .queries import entries_with_text, entry_batches
from .references import add_titles, choices, find, members


class ExportInput(Contract):
    type_key: Key


class ImportInput(ExportInput):
    csv: str = Field(min_length=1, max_length=4_000_000)
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=70, pattern=r"^[A-Za-z0-9_:-]+$")


class SearchInput(Contract):
    text: str = Field(min_length=1, max_length=120)
    limit: int = Field(default=30, ge=1, le=100)


FORMULA = ("=", "+", "-", "@")


GUARDED = ("text", "choice", "tags", "member", "record", "file")


def guard(text):
    """An apostrophe before text a spreadsheet would run as a formula."""
    return "'" + text if text.lstrip().startswith(FORMULA) else text


def unguard(text):
    return text[1:] if text.startswith("'") and text[1:].lstrip().startswith(FORMULA) else text


def parse_value(field, value, known):
    if value == "":
        return None
    kind = field["kind"]
    if kind in GUARDED:
        value = unguard(value)
    if kind == "tags":
        return [tag for tag in (" ".join(part.split()) for part in value.split(",")) if tag] or None
    if kind == "file":
        fail("csv_files", "Files cannot be imported. Leave that column out.", 422, {"field": field["key"]})
    if kind in ("member", "record"):
        return find(field, known[field["key"]], value)
    if kind == "number":
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError()
            return int(number) if number.is_integer() else number
        except ValueError:
            fail("csv_value", "A numeric CSV cell is invalid.", 422, {"field": field["key"]})
    if kind == "boolean":
        if value.casefold() not in ("true", "false", "1", "0"):
            fail("csv_value", "Boolean CSV cells must be true or false.", 422, {"field": field["key"]})
        return value.casefold() in ("true", "1")
    return value


def column_names(fields):
    """What each column is called in a file: the label people know, or the key where two share a label."""
    labels = [" ".join(field["label"].split()).casefold() for field in fields]
    keys = {field["key"] for field in fields}
    return {
        field["key"]: field["key"]
        if labels.count(label) > 1 or label in keys - {field["key"]}
        else field["label"]
        for field, label in zip(fields, labels, strict=True)
    }


def columns_in(headers, fields):
    """The field each column belongs to, by its key or by its label."""
    known = {" ".join(name.split()).casefold(): key for key, name in column_names(fields).items()}
    known |= {field["key"]: field["key"] for field in fields}
    found = []
    for header in headers:
        key = known.get(header) or known.get(" ".join(unguard(header).split()).casefold())
        if key is None or key in found:
            fail("csv_headers", f"This column does not fit: {header[:100]}", 422, {"name": header[:100]})
        found.append(key)
    return found


@transaction.atomic
def export_rows(actor, type_key):
    _, actor = transaction_actor(actor)
    typ = get_resource(actor, "type", type_key)
    require_read(actor, typ)
    fields = [f for f in typ.body["fields"] if field_visible(actor, f, typ.owner_id)]
    people = {m["key"]: m["name"] for m in members(actor)}
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    names = column_names(fields)
    writer.writerow([guard(names[f["key"]]) for f in fields])
    total = 0
    for row in (row for batch in entry_batches(actor, typ) for row in batch):
        total += 1
        values = []
        for field in fields:
            value = row["body"]["data"].get(field["key"])
            if value is not None and field["kind"] == "record":
                value = row["titles"][field["key"]]
            elif value is not None and field["kind"] == "member":
                value = people.get(value)
            if value is None:
                value = ""
            elif isinstance(value, bool):
                value = "true" if value else "false"
            elif field["kind"] == "file":
                value = ", ".join(file["filename"] for file in row["files"][field["key"]])
            elif isinstance(value, list):
                value = ", ".join(value)
            if isinstance(value, str) and field["kind"] in GUARDED:
                value = guard(value)
            values.append(value)
        writer.writerow(values)
    return {"filename": type_key + ".csv", "csv": output.getvalue(), "total": total}


@transaction.atomic
def import_rows(actor, data):
    _, actor = transaction_actor(actor)
    typ = get_resource(actor, "type", data.type_key)
    require_read(actor, typ)
    if actor.role == "viewer":
        fail("forbidden", "This member has read-only access.", 403)
    reader = csv.DictReader(io.StringIO(data.csv.lstrip("\ufeff"), newline=""), strict=True)
    fields = {f["key"]: f for f in typ.body["fields"] if field_visible(actor, f, typ.owner_id)}
    try:
        headers = reader.fieldnames
    except csv.Error:
        fail("csv_format", "The CSV file could not be read.", 422)
    if not headers:
        fail("csv_empty", "The CSV has no data rows.", 422)
    reader.fieldnames = headers = columns_in(headers, list(fields.values()))
    operations = []
    known = {
        key: choices(actor, fields[key]) for key in headers if fields[key]["kind"] in ("member", "record")
    }
    prefix = (
        "csv_"
        + hashlib.sha256(
            (data.type_key + "\0" + data.csv + "\0" + data.idempotency_key).encode()
        ).hexdigest()[:20]
    )
    try:
        for index, row in enumerate(reader):
            if index >= MOST_ROWS:
                fail("import_limit", f"Import is limited to {MOST_ROWS} rows.", 422, {"limit": MOST_ROWS})
            if None in row or any(value is None for value in row.values()):
                fail("csv_row", "A CSV row has the wrong number of cells.", 422, {"row": index + 2})
            values = {key: parse_value(fields[key], value, known) for key, value in row.items()}
            operations.append(
                {
                    "op": "records.create",
                    "key": f"{prefix}_{index}",
                    "type_key": data.type_key,
                    "data": values,
                }
            )
    except csv.Error:
        fail("csv_format", "The CSV file could not be read.", 422)
    if not operations:
        fail("csv_empty", "The CSV has no data rows.", 422)
    # One change, so an invalid row leaves nothing behind and one undo takes the whole file back.
    request = BulkCreate.model_validate(
        {
            "expected_version": data.expected_version,
            "idempotency_key": f"csv:{data.idempotency_key}",
            "summary": "Imported CSV rows",
            "operations": operations,
        }
    )
    receipt = execute(actor, request, source="import")
    return {"changes": [receipt], "created": len(operations), "version": receipt["version"]}


@transaction.atomic
def search_rows(actor, text, limit=30):
    _, actor = transaction_actor(actor)
    text = text.strip()
    if not text:
        fail("search_empty", "Enter text to search for.", 422)
    types = [
        t for t in resources(actor).filter(kind="type", archived=False).order_by("key") if readable(actor, t)
    ]
    output, truncated = [], len(types) > 25
    for typ in types[:25]:
        found, more = entries_with_text(actor, typ, text, limit - len(output))
        truncated = truncated or more
        output += [
            {"type_key": typ.key, "type_label": typ.body["label"], "matched": field, "record": record}
            for field, record in found
        ]
    return {"items": output, "truncated": truncated}


@transaction.atomic
def record_detail(actor, key):
    _, actor = transaction_actor(actor)
    obj = get_resource(actor, "record", key)
    require_read(actor, obj)
    typ = get_resource(actor, "type", obj.body["type_key"])
    return {"record": add_titles(actor, typ, [serialize(actor, obj, record_type=typ)])[0]}


def register_data_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/records/{key}")
    @db_endpoint
    def detail(request: Request, key: str):
        return record_detail(actor_for(request), key)

    @api.get("/api/archive")
    @db_endpoint
    @transaction.atomic
    def archive(request: Request):
        _, actor = transaction_actor(actor_for(request))
        return archived_items(actor)

    @api.post("/api/data/export")
    @db_endpoint
    def export(request: Request):
        data = ExportInput.model_validate_json(request.body)
        return export_rows(actor_for(request), data.type_key)

    @api.post("/api/data/import")
    @db_endpoint
    def import_csv(request: Request):
        return import_rows(actor_for(request), ImportInput.model_validate_json(request.body))

    @api.post("/api/search")
    @db_endpoint
    def search(request: Request):
        data = SearchInput.model_validate_json(request.body)
        return search_rows(actor_for(request), data.text, data.limit)
