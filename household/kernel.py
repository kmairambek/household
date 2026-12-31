"""Trusted execution boundary. All mutations serialize on the household row."""

import copy
import hashlib
import json
import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from pydantic import Field

from household_sdk.contracts import ChangeRequest, CreateRecord, Query, UndoRequest

from .models import ChangeSet, Household, Member, Resource


class KernelError(Exception):
    def __init__(self, code, message, status=400, params=None):
        self.code, self.message, self.status = code, message, status
        self.params = params or {}
        super().__init__(message)


def fail(code, message, status=400, params=None):
    raise KernelError(code, message, status, params)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def adult(actor):
    return actor.role in ("owner", "adult")


def scope_allows(scope, actor, owner_id):
    return (
        scope == "household"
        or (scope == "adults" and adult(actor))
        or (scope == "private" and actor.id == owner_id)
    )


def resources(actor):
    return Resource.objects.filter(household_id=actor.household_id)


def get_resource(actor, kind, key, archived=False):
    obj = resources(actor).filter(kind=kind, key=key).first()
    if obj is None or (obj.archived and not archived):
        fail("not_found", "Resource not found or unavailable", 404)
    return obj


def readable(actor, obj, cloud=False):
    if obj.archived:
        return False
    if obj.kind == "attachment":
        from .attachments import readable_field

        parent = resources(actor).filter(kind="record", key=obj.body["record_key"]).first()
        return bool(not cloud and parent and readable(actor, parent) and readable_field(actor, obj))
    if obj.kind == "record":
        typ = resources(actor).filter(kind="type", key=obj.body["type_key"], archived=False).first()
        return bool(
            typ and readable(actor, typ, cloud) and scope_allows(obj.body["visibility"], actor, obj.owner_id)
        )
    if obj.kind == "edge":
        return all(
            (r := resources(actor).filter(kind="record", key=obj.body[k]).first())
            and readable(actor, r, cloud)
            for k in ("from_key", "to_key")
        )
    if obj.kind == "view":
        return actor.id == obj.owner_id
    if obj.kind in ("workflow", "query"):
        typ = resources(actor).filter(kind="type", key=obj.body["type_key"], archived=False).first()
        return bool(
            typ
            and readable(actor, typ, cloud)
            and (obj.kind != "workflow" or actor.id == obj.owner_id or adult(actor))
        )
    policy = obj.body.get("policy", {})
    return scope_allows(policy.get("read", "household"), actor, obj.owner_id) and not (
        cloud and policy.get("sealed", False)
    )


def require_read(actor, obj):
    if not readable(actor, obj):
        fail("not_found", "Resource not found or unavailable", 404)


def require_write(actor, obj):
    if obj.kind == "view":
        # How someone sees a page is theirs alone, whatever their role.
        if obj.owner_id != actor.id:
            fail("forbidden", "Resource access denied", 403)
        return
    if actor.role == "viewer":
        fail("forbidden", "This member has read-only access", 403)
    if obj.kind == "attachment":
        require_write(actor, get_resource(actor, "record", obj.body["record_key"], archived=True))
    elif obj.kind == "edge":
        for endpoint in ("from_key", "to_key"):
            require_write(actor, get_resource(actor, "record", obj.body[endpoint], archived=True))
    elif obj.kind == "record":
        typ = get_resource(actor, "type", obj.body["type_key"])
        # Archived records may be restored, but their original policies still apply.
        if not readable(actor, typ) or not scope_allows(obj.body["visibility"], actor, obj.owner_id):
            fail("forbidden", "Record access denied", 403)
        if not scope_allows(typ.body["policy"]["write"], actor, obj.owner_id):
            fail("forbidden", "Record write denied", 403)
    else:
        if not adult(actor):
            fail("forbidden", "An adult member is required for configuration changes", 403)
        if not scope_allows(obj.body.get("policy", {}).get("read", "household"), actor, obj.owner_id):
            fail("forbidden", "Resource access denied", 403)
        if not scope_allows(obj.body.get("policy", {}).get("write", "adults"), actor, obj.owner_id):
            fail("forbidden", "Resource write denied", 403)


def field_visible(actor, field, owner_id, cloud=False):
    return scope_allows(field.get("read", "household"), actor, owner_id) and not (
        cloud and field.get("sealed")
    )


def serialize(actor, obj, cloud=False, *, record_type=None):
    body = copy.deepcopy(obj.body)
    if obj.kind == "type":
        body["fields"] = [f for f in body["fields"] if field_visible(actor, f, obj.owner_id, cloud)]
    if obj.kind == "record":
        typ = record_type or get_resource(actor, "type", body["type_key"])
        allowed = {
            f["key"]
            for f in typ.body["fields"]
            # Files never leave this server, and neither does which ones there are.
            if field_visible(actor, f, obj.owner_id, cloud) and not (cloud and f["kind"] == "file")
        }
        body["data"] = {k: v for k, v in body["data"].items() if k in allowed}
    return {
        "kind": obj.kind,
        "key": obj.key,
        "body": body,
        "owner_id": obj.owner_id,
        "version": obj.version,
    }


def web_address(value):
    """A public-style https address a browser can open. Never one that carries a password."""
    if not isinstance(value, str) or len(value) > 2000 or not value.isprintable() or " " in value:
        return False
    try:
        parts = urlsplit(value)
        return parts.scheme == "https" and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


def tag_list(value):
    """Several short words, each once. A comma separates them wherever they are written as text."""
    return (
        isinstance(value, list)
        and 1 <= len(value) <= 20
        and all(
            isinstance(tag, str)
            and 1 <= len(tag) <= 60
            and tag == " ".join(tag.split())
            and "," not in tag
            and tag.isprintable()
            for tag in value
        )
        and len({tag.casefold() for tag in value}) == len(value)
    )


def file_keys(value):
    """Which files an entry holds. Whether this person may use them is checked when they are placed."""
    return (
        isinstance(value, list)
        and 1 <= len(value) <= 20
        and all(isinstance(key, str) and re.fullmatch(r"file_[0-9a-f]{32}", key) for key in value)
        and len(set(value)) == len(value)
    )


def outside_limits(field, value):
    low, high = field.get("min"), field.get("max")
    return low is not None and value < low or high is not None and value > high


def validate_value(field, value):
    kind = field["kind"]
    if value is None:
        if field["required"]:
            fail(
                "invalid_record",
                f"{field['key']} is required",
                params={"field": field["key"], "kind": field["kind"]},
            )
        return
    valid = True
    if kind == "text":
        valid = isinstance(value, str) and len(value) <= 4000
    elif kind == "choice":
        valid = isinstance(value, str) and value in field["options"]
    elif kind == "boolean":
        valid = type(value) is bool
    elif kind == "number":
        valid = type(value) in (int, float) and abs(value) <= 1e15 and math.isfinite(value)
        if valid and outside_limits(field, value):
            low, high = field.get("min"), field.get("max")
            limits = f"from {low} to {high}" if None not in (low, high) else f"at least {low}"
            limits = f"at most {high}" if low is None else limits
            context = {"context": "min" if high is None else "max"} if None in (low, high) else {}
            fail(
                "out_of_range",
                f"{field['label']} must be {limits}",
                params={"field": field["label"], "min": low, "max": high, **context},
            )
    elif kind == "money":
        try:
            n = Decimal(value) if isinstance(value, str) else Decimal("NaN")
            valid = n.is_finite() and abs(n) <= Decimal("1000000000000") and n.as_tuple().exponent >= -2
        except InvalidOperation:
            valid = False
    elif kind in ("date", "datetime"):
        try:
            if not isinstance(value, str):
                raise ValueError
            if kind == "date":
                valid = date.fromisoformat(value).isoformat() == value
            else:
                valid = datetime.fromisoformat(value).tzinfo is not None
        except (ValueError, TypeError):
            valid = False
    elif kind == "tags":
        valid = tag_list(value)
    elif kind == "file":
        valid = file_keys(value)
    elif kind == "link":
        valid = web_address(value)
    elif kind == "member":
        valid = isinstance(value, str) and re.fullmatch(r"member_\d{1,18}", value)
    elif kind == "record":
        valid = isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value)
    if not valid:
        hint = {
            "number": "Use a JSON number such as 5, never a quoted string.",
            "boolean": "Use JSON true or false, never quoted strings.",
            "money": 'Use a decimal string such as "5.00".',
            "date": 'Use an ISO date string such as "2026-09-05".',
            "tags": 'Use a list of up to 20 different short words without commas, such as ["one", "two"].',
            "link": 'Use a complete web address that starts with "https://".',
            "member": "Use the key of a member of this household.",
            "record": "Use the key of an entry in the linked collection.",
            "file": "Only a person can add files, on a screen.",
        }.get(kind, "")
        if not field["required"]:
            hint += (
                " For an empty optional value, omit the field or use JSON null; do not use an empty string."
            )
        fail(
            "invalid_record",
            f"Invalid {kind} value for {field['key']}. {hint}".strip(),
            params={"field": field["key"], "kind": kind},
        )


def validate_data(actor, typ, data, owner_id, changed_keys, before=None, known=None):
    """`before` is what was saved. A link that stays as it was may point to something since removed."""
    from .references import check_references

    fields = {f["key"]: f for f in typ.body["fields"]}
    if data.keys() - fields.keys():
        fail("invalid_record", "Unknown record field")
    for key in changed_keys:
        if not field_visible(actor, fields[key], owner_id):
            fail("forbidden", "Cannot write a restricted field", 403)
    for key, field in fields.items():
        validate_value(field, data.get(key))
    before = before or {}
    changed = {key for key in changed_keys if data.get(key) != before.get(key)}
    check_references(actor, typ, data, changed, known)


def validate_query(actor, query):
    from .queries import validate_query as validate

    return validate(actor, query)


def query_rows(actor, query, cloud=False):
    from .queries import query_rows as run

    return run(actor, query, cloud=cloud)


def receipt(change, actor=None):
    actor = actor or change.actor
    summary = (
        change.summary
        if change.actor_role and change.actor_role == actor.role
        else "Earlier change; summary unavailable under current access"
    )
    return {
        "id": str(change.id),
        "version": change.version,
        "summary": summary,
        "source": change.source,
        "operation_count": len(change.changes),
        "created_at": change.created_at.isoformat(),
        "undo_of": str(change.undo_of_id) if change.undo_of_id else None,
    }


def snapshot(obj):
    return (
        {"body": copy.deepcopy(obj.body), "owner_id": obj.owner_id, "archived": obj.archived} if obj else None
    )


def transaction_actor(actor):
    # Fetch membership anew inside the same transaction/lock used by all writes.
    home = Household.objects.select_for_update().filter(pk=actor.household_id).first()
    if home is None:
        fail("not_found", "Household not found", 404)
    if home.deleted_at is not None:
        fail("household_deleted", "This household has been deleted", 404)
    current = (
        Member.objects.select_related("user")
        .filter(pk=actor.pk, household=home, user__is_active=True, is_active=True)
        .first()
    )
    if not current:
        fail("unauthorized", "Membership is no longer active", 401)
    current.household = home
    current.device = getattr(actor, "device", None)
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '5000ms'")
            cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home.id)])
    return home, current


def replay(actor, key, request_hash):
    old = ChangeSet.objects.filter(household_id=actor.household_id, idempotency_key=key).first()
    if old:
        if old.actor_id != actor.id or old.request_hash != request_hash:
            fail("idempotency_conflict", "Idempotency key was already used for a different request", 409)
        return receipt(old)


def write_resource(actor, kind, key, body, changes, create=False, archived=False):
    old = resources(actor).filter(kind=kind, key=key).first()
    if create and old:
        fail("already_exists", "Resource key is already in use", 409)
    if old:
        require_write(actor, old)
    if kind == "attachment" and not archived and (old is None or old.archived):
        from .attachments import require_room

        require_room(actor, body, key)
    before = snapshot(old)
    obj = old or Resource(household_id=actor.household_id, kind=kind, key=key, owner=actor)
    obj.body, obj.archived, obj.version = body, archived, actor.household.version + 1
    obj.save()
    changes.append({"kind": kind, "key": key, "before": before, "after": snapshot(obj)})
    return obj


def target(actor, op):
    """The one item an operation writes."""
    from .pages import view_key

    if op.op == "ui.arrange_page":
        return "view", view_key(actor, op.key)
    if op.op == "ui.set_theme":
        return "theme", "theme"
    if op.op.startswith("config."):
        return op.kind, op.key
    kinds = {
        "schema.put_type": "type",
        "schema.put_relation": "relation",
        "records.link": "edge",
        "records.unlink": "edge",
        "query.save": "query",
        "ui.put_page": "page",
        "workflow.put": "workflow",
    }
    return kinds.get(op.op) or ("attachment" if op.op.startswith("files.") else "record"), op.key


def matching(actor, items):
    """The stored items with these kinds and keys."""
    keys = {}
    for kind, key in items:
        keys.setdefault(kind, set()).add(key)
    wanted = Q()
    for kind, names in keys.items():
        wanted |= Q(kind=kind, key__in=names)
    return resources(actor).filter(wanted) if keys else resources(actor).none()


def check_read_version(home, version):
    # A client can be ahead only after a restore from backup. Its view describes another history.
    if version > home.version:
        fail("version_unknown", "Load the household again, then retry with a new key.", 409)


def execute_op(actor, op, changes):
    from .attachments import apply_file_op, place_files
    from .configuration import (
        apply_config_op,
        check_fields,
        check_free,
        check_page,
        check_type_change,
        check_workflow,
    )
    from .pages import arrange_page, keep_unseen_blocks, keep_unseen_fields

    name = op.op
    if name == "ui.arrange_page":
        arrange_page(actor, op, changes)
        return
    if not name.startswith(("records.", "files.")) and not adult(actor):
        fail("forbidden", "An adult member is required for configuration changes", 403)
    if name == "schema.put_type":
        old = resources(actor).filter(kind="type", key=op.key).first()
        definition = op.definition.model_dump()
        if old:
            if old.archived:
                fail(
                    "archived_key",
                    "A removed collection uses this key. Bring it back or choose another key",
                    409,
                )
            require_write(actor, old)
            definition = keep_unseen_fields(actor, old, op.definition).model_dump()
        check_fields(actor, op.key, definition)
        if old:
            check_type_change(actor, op.key, old.body, definition)
        write_resource(actor, "type", op.key, definition, changes)
    elif name == "records.create":
        typ = get_resource(actor, "type", op.type_key)
        require_read(actor, typ)
        body = {"type_key": op.type_key, "data": op.data, "visibility": op.visibility}
        stub = Resource(kind="record", body=body, owner=actor)
        require_write(actor, stub)
        validate_data(actor, typ, op.data, actor.id, op.data.keys())
        write_resource(actor, "record", op.key, body, changes, create=True)
        place_files(actor, typ, op.key, op.data, None, changes)
    elif name == "records.update":
        obj = get_resource(actor, "record", op.key)
        require_write(actor, obj)
        body = copy.deepcopy(obj.body)
        body["data"].update(op.data)
        if op.visibility and op.visibility != body["visibility"]:
            if obj.owner_id != actor.id:
                fail("visibility_owner", "Only the person who added this can change who sees it", 403)
            body["visibility"] = op.visibility
            require_write(actor, Resource(kind="record", body=body, owner=actor))
        typ, earlier = get_resource(actor, "type", body["type_key"]), obj.body["data"]
        validate_data(actor, typ, body["data"], obj.owner_id, op.data.keys(), earlier)
        write_resource(actor, "record", op.key, body, changes)
        place_files(actor, typ, op.key, body["data"], earlier, changes)
    elif name in ("records.archive", "records.restore"):
        obj = get_resource(actor, "record", op.key, archived=True)
        require_write(actor, obj)
        if name == "records.restore":
            typ = get_resource(actor, "type", obj.body["type_key"])
            validate_data(actor, typ, obj.body["data"], obj.owner_id, ())
        write_resource(actor, "record", op.key, obj.body, changes, archived=name == "records.archive")
    elif name.startswith("files."):
        apply_file_op(actor, op, changes)
    elif name.startswith("config."):
        apply_config_op(actor, op, changes)
    elif name == "schema.put_relation":
        for key in (op.from_type, op.to_type):
            require_read(actor, get_resource(actor, "type", key))
        check_free(actor, "relation", op.key)
        body = op.model_dump(exclude={"op", "key"})
        old = resources(actor).filter(kind="relation", key=op.key).first()
        if old and any(old.body[k] != body[k] for k in ("from_type", "to_type")):
            fail("non_additive_schema", "Relation endpoints cannot change")
        write_resource(actor, "relation", op.key, body, changes)
    elif name == "records.link":
        rel = get_resource(actor, "relation", op.relation_key)
        for key, endpoint in ((op.from_key, "from_type"), (op.to_key, "to_type")):
            obj = get_resource(actor, "record", key)
            require_write(actor, obj)
            if obj.body["type_key"] != rel.body[endpoint]:
                fail("invalid_relation", "Record does not match relation endpoint")
        write_resource(actor, "edge", op.key, op.model_dump(exclude={"op", "key"}), changes, create=True)
    elif name == "records.unlink":
        obj = get_resource(actor, "edge", op.key)
        for key in ("from_key", "to_key"):
            require_write(actor, get_resource(actor, "record", obj.body[key]))
        write_resource(actor, "edge", op.key, obj.body, changes, archived=True)
    elif name == "query.save":
        validate_query(actor, op.definition)
        check_free(actor, "query", op.key)
        write_resource(actor, "query", op.key, op.definition.model_dump(), changes)
    elif name == "ui.put_page":
        check_page(actor, op.definition)
        old = resources(actor).filter(kind="page", key=op.key).first()
        # A removed page's text is replaced, so its key may start again with another audience.
        if old and not old.archived and old.body["policy"] != op.definition.policy.model_dump():
            fail("immutable_policy", "Existing page policy cannot change in v1")
        definition = op.definition
        if old and not old.archived:
            require_write(actor, old)
            definition = keep_unseen_blocks(actor, old.body, definition)
        write_resource(actor, "page", op.key, definition.model_dump(), changes)
    elif name == "workflow.put":
        check_workflow(actor, op.definition)
        check_free(actor, "workflow", op.key)
        write_resource(actor, "workflow", op.key, op.definition.model_dump(), changes)
    elif name == "ui.set_theme":
        write_resource(actor, "theme", "theme", op.model_dump(exclude={"op"}), changes)
    else:
        fail("unsupported_operation", "Unsupported operation")


MOST_RESOURCES = 100_000  # In one household. docs/deployment.md has the measurements behind it.
MOST_ROWS = 5000  # In one file.


class BulkCreate(ChangeRequest):
    """Entries read from a file this person chose. Built here only, never accepted from a request."""

    operations: list[CreateRecord] = Field(min_length=1, max_length=MOST_ROWS)


@transaction.atomic
def execute(actor, request: ChangeRequest, source="member"):
    from .configuration import about, affected, refuse_broken

    home, actor = transaction_actor(actor)
    request_hash = digest({"request": request.model_dump(), "source": source})
    existing = replay(actor, request.idempotency_key, request_hash)
    if existing:
        return existing
    if actor.role == "viewer" and any(op.op != "ui.arrange_page" for op in request.operations):
        fail("forbidden", "This member has read-only access", 403)
    check_read_version(home, request.expected_version)
    targets = {target(actor, op) for op in request.operations}
    if home.version > request.expected_version:
        # Everything else is checked again below against what is saved now, so only an item this
        # person has not seen in its present form is a conflict.
        newer = list(matching(actor, targets).filter(version__gt=request.expected_version))
        if newer:
            about("version_conflict", "{names} changed after you opened it. Refresh and retry", actor, newer)
    if not isinstance(request, BulkCreate) and len(request.model_dump_json().encode("utf-8")) > 200000:
        fail("budget_exceeded", "ChangeSet exceeds 200 KB", 413)
    if resources(actor).count() + len(request.operations) > MOST_RESOURCES:
        fail("budget_exceeded", "Household resource budget reached", 422)
    changes = []
    # Only a change to something others build on can break what they made.
    shared = [item for item in targets if item[0] in ("type", "query")]
    before = affected(actor, shared)
    if isinstance(request, BulkCreate):
        create_many(actor, request.operations, changes)
    else:
        for op in request.operations:
            execute_op(actor, op, changes)
    refuse_broken(actor, before, affected(actor, shared))
    home.version += 1
    home.save(update_fields=["version"])
    change = ChangeSet.objects.create(
        household=home,
        actor=actor,
        actor_role=actor.role,
        version=home.version,
        idempotency_key=request.idempotency_key,
        request_hash=request_hash,
        summary=request.summary,
        source=source,
        changes=changes,
    )
    return receipt(change)


def create_many(actor, operations, changes):
    """Every check of a single new entry, with what the entries of one collection share looked up once."""
    from .references import choices

    typ = get_resource(actor, "type", operations[0].type_key)
    require_read(actor, typ)
    keys = {op.key for op in operations}
    if len(keys) < len(operations) or resources(actor).filter(kind="record", key__in=keys).exists():
        fail("already_exists", "Resource key is already in use", 409)
    used = {name for op in operations for name in op.data}
    known = {
        field["key"]: choices(actor, field)
        for field in typ.body["fields"]
        if field["kind"] in ("member", "record") and field["key"] in used
    }
    files = {field["key"] for field in typ.body["fields"] if field["kind"] == "file"}
    rows, allowed = [], set()
    for op in operations:
        if op.type_key != typ.key or files & op.data.keys():
            fail("invalid_record", "Entries created together share one collection and hold no files")
        body = {"type_key": op.type_key, "data": op.data, "visibility": op.visibility}
        row = Resource(household_id=actor.household_id, kind="record", key=op.key, owner=actor, body=body)
        if op.visibility not in allowed:
            require_write(actor, row)
            allowed.add(op.visibility)
        validate_data(actor, typ, op.data, actor.id, op.data.keys(), known=known)
        row.version = actor.household.version + 1
        rows.append(row)
    Resource.objects.bulk_create(rows, batch_size=500)
    changes += [{"kind": "record", "key": row.key, "before": None, "after": snapshot(row)} for row in rows]


def undoable(actor, changes):
    """Which of these changes nothing has touched since. The rest would overwrite later work."""
    current = {
        (obj.kind, obj.key): snapshot(obj)
        for obj in matching(actor, {(i["kind"], i["key"]) for change in changes for i in change.changes})
    }
    return {
        change.id
        for change in changes
        if change.actor_role == actor.role
        and (actor.role != "viewer" or change.personal)
        and all(current.get(name) == after for name, after in results(change).items())
    }


def results(change):
    """How a change left each of its items."""
    return {(item["kind"], item["key"]): item["after"] for item in change.changes}


@transaction.atomic
def undo(actor, change_id, request: UndoRequest):
    from .configuration import about, affected, check_type_undo, refuse_broken

    home, actor = transaction_actor(actor)
    request_hash = digest({"undo": str(change_id), **request.model_dump()})
    existing = replay(actor, request.idempotency_key, request_hash)
    if existing:
        return existing
    change = ChangeSet.objects.filter(household=home, id=change_id, actor=actor).first()
    if not change:
        fail("not_found", "Change not found", 404)
    check_read_version(home, request.expected_version)
    left = results(change)
    saved = {(obj.kind, obj.key): obj for obj in matching(actor, left)}
    newer = [obj for name, obj in saved.items() if snapshot(obj) != left[name]]
    if newer:
        about("undo_conflict", "{names} changed again later, so this cannot be undone", actor, newer)
    before = affected(actor, left)
    inverses, allowed, created = [], set(), []
    for item in reversed(change.changes):
        obj = saved.get((item["kind"], item["key"]))
        if obj is None:
            fail("not_found", "Resource not found or unavailable", 404)
        # A file of thousands of entries asks the same question about each of them.
        asked = (obj.body["type_key"], obj.body["visibility"], obj.owner_id) if obj.kind == "record" else None
        if asked is None or asked not in allowed:
            require_write(actor, obj)
            allowed = allowed | {asked} if asked else set()
        if obj.kind == "record" and item["before"] is not None:
            previous_data = item["before"]["body"]["data"]
            current_data = obj.body["data"]
            changed_keys = {
                key
                for key in previous_data.keys() | current_data.keys()
                if previous_data.get(key) != current_data.get(key)
            }
            validate_data(
                actor,
                get_resource(actor, "type", obj.body["type_key"]),
                previous_data,
                obj.owner_id,
                changed_keys,
                # What it pointed to was checked when it was saved, and may be gone by now.
                previous_data,
            )
        replaced = snapshot(obj)
        if item["before"] is None:
            # Retain tombstones and history; undoing this undo restores the object.
            obj.archived = True
        else:
            obj.body = item["before"]["body"]
            obj.owner_id = item["before"]["owner_id"]
            obj.archived = item["before"]["archived"]
        if obj.kind == "attachment" and not obj.archived:
            from .attachments import require_room

            require_room(actor, obj.body, obj.key)
        obj.version = home.version + 1
        if obj.kind == "record" and item["before"] is None:
            created.append(obj)
        else:
            obj.save()
        inverses.append({"kind": obj.kind, "key": obj.key, "before": replaced, "after": snapshot(obj)})
    if created:
        away = {"archived": True, "version": home.version + 1, "updated_at": timezone.now()}
        resources(actor).filter(pk__in=[obj.pk for obj in created]).update(**away)
    for item in inverses:
        if item["kind"] == "type":
            collection = get_resource(actor, "type", item["key"], archived=True)
            check_type_undo(actor, collection, item["before"], item["after"], change.version)
    refuse_broken(actor, before, affected(actor, left))
    home.version += 1
    home.save(update_fields=["version"])
    result = ChangeSet.objects.create(
        household=home,
        actor=actor,
        actor_role=actor.role,
        version=home.version,
        idempotency_key=request.idempotency_key,
        request_hash=request_hash,
        summary="Undo: " + receipt(change, actor)["summary"][:234],
        source="undo",
        changes=inverses,
        undo_of=change,
    )
    return receipt(result)


@transaction.atomic
def describe(actor, cloud=False, layouts=False):
    """What this person may see. `cloud` leaves out what may not leave the server; `layouts` adds the
    shared pages, saved queries and reminders for an assistant the person connected themselves."""
    from .pages import shown_components, uses_sealed
    from .queries import query_fields
    from .references import member_key, members

    home, actor = transaction_actor(actor)
    output = []
    removed_relations = set(
        resources(actor).filter(kind="relation", archived=True).values_list("key", flat=True)
    )
    for obj in (
        resources(actor)
        .filter(archived=False)
        .exclude(kind__in=["record", "attachment"])
        .order_by("kind", "key")
    ):
        if not readable(actor, obj, cloud):
            continue
        # Pages, queries and workflow strings can summarize private data. For cloud
        # context send only safe type schemas, never stored free-form UI narratives.
        if cloud and obj.kind != "type" and (not layouts or obj.kind == "view"):
            continue
        if obj.kind == "relation":
            if not all(
                readable(actor, get_resource(actor, "type", obj.body[k]), cloud)
                for k in ("from_type", "to_type")
            ):
                continue
        if obj.kind == "edge" and obj.body["relation_key"] in removed_relations:
            continue
        if cloud and obj.kind == "workflow":
            if uses_sealed(get_resource(actor, "type", obj.body["type_key"]), {obj.body.get("date_field")}):
                continue
        if obj.kind == "query":
            try:
                query = Query.model_validate(obj.body)
                if uses_sealed(validate_query(actor, query), query_fields(query)) and cloud:
                    continue
            except KernelError:
                continue
        # Only the page owner sees free text. Shared static page text is authored by
        # adults intentionally; data bindings always authorize as the viewer.
        item = serialize(actor, obj, cloud)
        if obj.kind == "query":
            item["body"] = Query.model_validate(obj.body).model_dump()
        if obj.kind == "page":
            item["body"]["components"] = shown_components(actor, item["body"]["components"], cloud)
        output.append(item)
    # Names of people and of the household never leave the server.
    named = not cloud
    return {
        "protocol": "household.v1",
        "household": {
            **({"id": str(home.id), "name": home.name} if named else {}),
            "version": home.version,
            "cloud_enabled": home.cloud_enabled,
            "cloud_records_enabled": home.cloud_records_enabled,
            "locale": home.locale,
            "timezone": home.timezone,
            "currency": home.currency,
        },
        "member": {
            **({"id": actor.id, "name": actor.user.first_name or actor.user.username} if named else {}),
            "key": member_key(actor),
            "role": actor.role,
        },
        "members": members(actor, named),
        "resources": output,
    }
