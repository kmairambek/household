"""Bounded CSV and search interfaces, using the same record permissions/executor."""

import csv
import hashlib
import io
import math

from django.db import transaction
from django_bolt import Request
from pydantic import Field

from household_sdk.contracts import ChangeRequest, Contract, Key, Query

from .configuration import archived_items
from .kernel import (
    execute,
    fail,
    field_visible,
    get_resource,
    query_rows,
    readable,
    require_read,
    resources,
    serialize,
    transaction_actor,
    validate_data,
)
from .queries import entries_with_text
from .references import add_titles, choices, find, members


class ExportInput(Contract):
    type_key: Key


class ImportInput(ExportInput):
    csv: str = Field(min_length=1, max_length=180000)
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=70, pattern=r"^[A-Za-z0-9_:-]+$")


class SearchInput(Contract):
    text: str = Field(min_length=1, max_length=120)
    limit: int = Field(default=30, ge=1, le=100)


FORMULA = ("=", "+", "-", "@")


def parse_value(field, value, known):
    if value == "":
        return None
    kind = field["kind"]
    if kind == "tags":
        return [tag for tag in (" ".join(part.split()) for part in value.split(",")) if tag] or None
    if kind == "file":
        fail("csv_files", "Files cannot be imported. Leave that column out.", 422, {"field": field["key"]})
    if kind in ("member", "record"):
        # The export writes an apostrophe before text a spreadsheet would run as a formula.
        guarded = value.startswith("'") and value[1:].lstrip().startswith(FORMULA)
        return find(field, known[field["key"]], value[1:] if guarded else value)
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


@transaction.atomic
def export_rows(actor, type_key):
    _, actor = transaction_actor(actor)
    typ = get_resource(actor, "type", type_key)
    require_read(actor, typ)
    result = query_rows(actor, Query(type_key=type_key, limit=200))
    if result["truncated"]:
        fail("export_limit", "Export is limited to 200 rows per type.", 422, {"limit": 200})
    fields = [f for f in typ.body["fields"] if field_visible(actor, f, typ.owner_id)]
    people = {m["key"]: m["name"] for m in members(actor)}
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([f["key"] for f in fields])
    for row in result["rows"]:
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
            if (
                isinstance(value, str)
                and field["kind"] in ("text", "choice", "tags", "member", "record", "file")
                and value.lstrip().startswith(FORMULA)
            ):
                value = "'" + value  # spreadsheet formula injection protection
            values.append(value)
        writer.writerow(values)
    return {"filename": type_key + ".csv", "csv": output.getvalue(), "total": result["total"]}


@transaction.atomic
def import_rows(actor, data):
    _, actor = transaction_actor(actor)
    typ = get_resource(actor, "type", data.type_key)
    require_read(actor, typ)
    if actor.role == "viewer":
        fail("forbidden", "This member has read-only access.", 403)
    reader = csv.DictReader(io.StringIO(data.csv.lstrip("\ufeff"), newline=""), strict=True)
    fields = {f["key"]: f for f in typ.body["fields"]}
    try:
        headers = reader.fieldnames
    except csv.Error:
        fail("csv_format", "The CSV file could not be read.", 422)
    if not headers or len(set(headers)) != len(headers) or set(headers) - fields.keys():
        fail("csv_headers", "CSV headers must be unique field keys from this type.", 422)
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
            if index >= 200:
                fail("import_limit", "Import is limited to 200 rows.", 422, {"limit": 200})
            if None in row or any(value is None for value in row.values()):
                fail("csv_row", "A CSV row has the wrong number of cells.", 422, {"row": index + 2})
            values = {key: parse_value(fields[key], value, known) for key, value in row.items()}
            validate_data(actor, typ, values, actor.id, values.keys())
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
    receipts = []
    # All batches share an outer transaction, so an invalid later row or a stale
    # version never leaves a partially imported file. Replay keys are stable.
    for start in range(0, len(operations), 40):
        batch = start // 40
        req = ChangeRequest.model_validate(
            {
                "expected_version": data.expected_version + batch,
                "idempotency_key": f"csv:{data.idempotency_key}:{batch}",
                "summary": "Imported CSV rows",
                "operations": operations[start : start + 40],
            }
        )
        receipts.append(execute(actor, req, source="import"))
    return {"changes": receipts, "created": len(operations), "version": receipts[-1]["version"]}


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
