"""Rules for changing collections, pages, queries, connections and reminders after first use."""

from django.db.models import TextField
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast

from household_sdk.contracts import PageDef, Query, WorkflowDef

from .kernel import (
    KernelError,
    adult,
    fail,
    field_visible,
    get_resource,
    outside_limits,
    readable,
    require_read,
    require_write,
    resources,
    scope_allows,
    serialize,
    validate_query,
    write_resource,
)
from .models import Resource
from .queries import query_fields
from .references import check_target
from .storage import kind_of

CONFIG_KINDS = ("type", "page", "query", "relation", "workflow")


def refuse(code, message, **params):
    fail(code, message, 409, params)


def check_type_change(actor, key, old, new):
    """Allow what keeps every saved value valid; explain anything else."""
    if new["policy"] != old["policy"]:
        refuse("type_policy_fixed", "Who can read and write a collection is fixed once it exists")
    fields = {field["key"]: field for field in new["fields"]}
    before = {field["key"]: field for field in old["fields"]}
    for name, field in before.items():
        label = field["label"]
        changed = fields.get(name)
        if changed is None:
            refuse("field_removed", f"Hide {label} instead of removing it, so saved values stay", field=label)
        if changed["kind"] != field["kind"] or changed["type_key"] != field.get("type_key"):
            refuse("field_kind_fixed", f"{label} already holds another kind of value", field=label)
        if any(changed[part] != field[part] for part in ("read", "sealed")):
            refuse("field_policy_fixed", f"Who can see {label} is fixed once it exists", field=label)
        if changed["required"] and not field["required"]:
            refuse(
                "field_required_fixed",
                f"Saved entries may have no {label}, so it stays optional",
                field=label,
            )
        # Archived entries count: they can come back.
        check_options(actor, key, field, changed)
        check_limits(actor, key, field, changed)
        check_accept(actor, key, field, changed)
    for name in fields.keys() - before.keys():
        if fields[name]["required"]:
            refuse(
                "field_required_fixed",
                f"Saved entries have no {fields[name]['label']}, so it must be optional",
                field=fields[name]["label"],
            )


def saved_values(actor, type_key, field_key, **only):
    # KeyTransform keeps double underscores in a field key literal.
    return (
        resources(actor)
        .filter(kind="record", body__type_key=type_key, **only)
        .annotate(saved=Cast(KeyTextTransform(field_key, KeyTransform("data", "body")), TextField()))
    )


def check_options(actor, type_key, old, new, **only):
    missing = set(old["options"]) - set(new["options"])
    if not missing:
        return
    found = saved_values(actor, type_key, old["key"], **only).filter(saved__in=missing)
    if in_use := set(found.values_list("saved", flat=True)):
        options = ", ".join(sorted(in_use))
        refuse(
            "option_in_use",
            f"Saved entries use {options}. Keep it in {old['label']}",
            field=old["label"],
            options=options,
        )


def check_limits(actor, type_key, old, new, **only):
    if new["kind"] != "number" or all(new.get(end) == old.get(end) for end in ("min", "max")):
        return
    found = saved_values(actor, type_key, old["key"], **only).filter(saved__isnull=False)
    outside = sorted({n for n in map(float, found.values_list("saved", flat=True)) if outside_limits(new, n)})
    if outside:
        values = ", ".join(f"{n:g}" for n in outside[:5]) + ("…" if len(outside) > 5 else "")
        refuse(
            "limit_in_use",
            f"Saved entries hold {values}. Choose limits for {old['label']} that include them",
            field=old["label"],
            values=values,
        )


def check_accept(actor, type_key, old, new, **only):
    earlier, accept = old.get("accept") or [], new.get("accept") or []
    if new["kind"] != "file" or not accept or earlier and set(earlier) <= set(accept):
        return
    records = set(saved_values(actor, type_key, old["key"], **only).values_list("key", flat=True))
    kinds = {
        kind_of(body["mime_type"])
        for body in resources(actor)
        .filter(kind="attachment", archived=False, body__field=old["key"])
        .values_list("body", flat=True)
        if body["record_key"] in records
    }
    if kinds - set(accept):
        refuse(
            "accept_in_use",
            f"{old['label']} already holds other kinds of files. Keep accepting them",
            field=old["label"],
        )


def check_fields(actor, key, definition):
    """A field that points to a collection needs that collection, and is seen by nobody who cannot see it."""
    for field in definition["fields"]:
        if field["type_key"] not in (None, key) and not field["hidden"]:
            check_target(actor, field, definition["policy"]["read"])


def check_type_undo(actor, obj, before, after, since):
    """Taking a change back must leave every live entry valid, whoever added it later."""
    if after["archived"]:
        added = resources(actor).filter(
            kind="record", body__type_key=obj.key, archived=False, version__gt=since
        )
        if not before["archived"] and (count := added.count()):
            refuse(
                "undo_entries",
                f"{label_of(obj)} has {count} entries saved later. Remove those first",
                collection=label_of(obj),
                count=count,
            )
        return
    fields = {field["key"]: field for field in after["body"]["fields"]}
    for field in before["body"]["fields"]:
        key, label = field["key"], field["label"]
        saved = saved_values(actor, obj.key, key, archived=False)
        earlier = fields.get(key)
        if earlier is None:
            if saved.filter(saved__isnull=False).exists():
                refuse("undo_field", f"Saved entries use {label}. Hide the field instead", field=label)
            continue
        if earlier["required"] and not field["required"] and saved.filter(saved__isnull=True).exists():
            refuse(
                "field_required_fixed",
                f"Saved entries may have no {label}, so it stays optional",
                field=label,
            )
        check_options(actor, obj.key, field, earlier, archived=False)
        check_limits(actor, obj.key, field, earlier, archived=False)
        check_accept(actor, obj.key, field, earlier, archived=False)


def check_page(actor, definition: PageDef):
    for c in definition.components:
        type_key = c.type_key
        if c.query_key:
            q = get_resource(actor, "query", c.query_key)
            query = Query.model_validate(q.body)
            validate_query(actor, query)
            if type_key and type_key != q.body["type_key"]:
                fail("invalid_page", "Component type differs from saved query")
            if c.kind == "metric" and not q.body["aggregate"]:
                fail("invalid_page", "Metric saved queries need an aggregate")
            if c.kind == "daily_totals" and not (query.group_by and query.group_by.bucket == "day"):
                fail("invalid_page", "Daily totals need a saved daily sum query")
            if c.kind == "chart":
                if not query.aggregate:
                    fail("invalid_page", "Charts require an aggregate")
                if (c.chart.type == "progress") == bool(query.group_by):
                    fail(
                        "invalid_page",
                        "Progress requires an ungrouped query; other charts require grouping",
                    )
            if c.compare and not query.compare:
                fail("invalid_page", "Metric comparison requires a comparison query")
            if c.kind == "agenda" and q.body.get("aggregate"):
                fail("invalid_page", "Agenda queries must return records")
            type_key = q.body["type_key"]
        elif c.compare:
            fail("invalid_page", "Metric comparison requires a saved query")
        if type_key:
            typ = get_resource(actor, "type", type_key)
            require_read(actor, typ)
            allowed = {f["key"] for f in typ.body["fields"] if field_visible(actor, f, typ.owner_id)}
            if set(c.fields) - allowed:
                fail("invalid_page", "Component references unavailable fields")
            if c.kind == "agenda":
                date_field = next(f for f in typ.body["fields"] if f["key"] == c.fields[0])
                if date_field["kind"] not in ("date", "datetime") or (
                    c.date_mode == "yearly" and date_field["kind"] != "date"
                ):
                    fail(
                        "invalid_page",
                        "Agenda needs a visible date or datetime field first; yearly mode needs a date",
                    )


def check_workflow(actor, definition: WorkflowDef):
    typ = get_resource(actor, "type", definition.type_key)
    require_read(actor, typ)
    every = definition.every
    kinds = ("date",) if not every else ("datetime",) if every.unit == "hour" else ("date", "datetime")
    needed = {definition.date_field: kinds} if definition.schedule != "weekly" else {}
    if every and every.until_field:
        needed[every.until_field] = ("date",)
    for key, allowed in needed.items():
        field = next((f for f in typ.body["fields"] if f["key"] == key), None)
        if not field or field["kind"] not in allowed or not field_visible(actor, field, typ.owner_id):
            if every and every.unit == "hour" and field and field["kind"] == "date":
                fail("workflow_time", "A reminder that repeats by the hour needs a field with date and time")
            fail("invalid_workflow", "Reminders need a visible date field")


class Everyone:
    """Reads anything, to ask only whether parts still fit together. Never used to show or save data."""

    role = "owner"

    class _Id:
        def __eq__(self, other):
            return True

    def __init__(self, household_id):
        self.household_id, self.id = household_id, self._Id()


def works(obj):
    """The item's own rules still hold, whoever may read it."""
    actor, body = Everyone(obj.household_id), obj.body
    try:
        if obj.kind == "query":
            validate_query(actor, Query.model_validate(body))
        elif obj.kind == "page":
            check_page(actor, PageDef.model_validate(body))
        elif obj.kind == "workflow":
            check_workflow(actor, WorkflowDef.model_validate(body))
        elif obj.kind == "relation":
            for key in (body["from_type"], body["to_type"]):
                get_resource(actor, "type", key)
        elif obj.kind == "type":
            for key in linked_types(obj):
                get_resource(actor, "type", key)
        return True
    except (KernelError, ValueError):
        return False


def affected(actor, touched):
    """Live configuration among these items or built on them, and whether it works."""
    found = {}
    for kind, key in touched:
        if kind in CONFIG_KINDS:
            for obj in resources(actor).filter(kind=kind, key=key, archived=False):
                found[(kind, key)] = obj
        for obj in dependents(actor, kind, key):
            found[(obj.kind, obj.key)] = obj
            if obj.kind == "query":
                found.update({(page.kind, page.key): page for page in dependents(actor, "query", obj.key)})
    return {name: (obj, works(obj)) for name, obj in found.items()}


def refuse_broken(actor, before, after):
    """People change different things at once; nobody's page may stop working because of it."""
    broken = [obj for name, (obj, ok) in after.items() if not ok and before.get(name, (None, True))[1]]
    if broken:
        about(
            "would_break",
            "This would stop {names} from working. Change that first",
            actor,
            broken,
        )


def names_for(actor, items):
    """What this person calls these items. Anything they may not see is left out."""
    names = []
    for obj in items:
        if obj.kind == "query":
            # A saved query has no name of its own; people know the page that shows it.
            names += [label_of(p) for p in dependents(actor, "query", obj.key) if readable(actor, p)]
        elif obj.kind == "view":
            page = resources(actor).filter(kind="page", key=obj.body["page_key"]).first()
            names += [label_of(page)] if page and visible_config(actor, page) else []
        elif obj.kind in ("theme", "edge") or not visible_config(actor, obj) or not binding_seen(actor, obj):
            continue
        elif obj.kind == "attachment":
            names.append(obj.body["filename"])
        elif obj.kind == "record":
            typ = get_resource(actor, "type", obj.body["type_key"])
            shown = serialize(actor, obj, record_type=typ)["body"]["data"]
            title = shown.get(typ.body["title_field"])
            names.append(typ.body["label"] if title is None else str(title))
        else:
            names.append(label_of(obj))
    return list(dict.fromkeys(names))


def about(code, text, actor, items):
    """Refuse and name the items. Clients translate by code, and `context` picks the nameless text."""
    names = names_for(actor, items)
    shown = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
    refuse(
        code,
        text.format(names=shown or "something you cannot see"),
        names=shown,
        **({} if shown else {"context": "unnamed"}),
    )


def label_of(obj):
    return obj.body.get("plural") or obj.body.get("title") or obj.body.get("label") or obj.key


def linked_types(typ):
    """The other collections whose entries can be chosen in this one. A hidden field asks for nothing."""
    return {
        field["type_key"] for field in typ.body["fields"] if field.get("type_key") and not field.get("hidden")
    } - {typ.key}


def dependents(actor, kind, key):
    """Live configuration that stops working without this item."""

    def uses(obj):
        if kind == "query":
            return any(c.get("query_key") == key for c in obj.body.get("components", []))
        if obj.kind == "relation":
            return key in (obj.body["from_type"], obj.body["to_type"])
        if obj.kind == "page":
            return any(c.get("type_key") == key for c in obj.body["components"])
        if obj.kind == "type":
            return key in linked_types(obj)
        return obj.body["type_key"] == key

    kinds = {"query": ["page"], "type": ["page", "query", "relation", "type", "workflow"]}.get(kind, [])
    return [
        obj for obj in resources(actor).filter(kind__in=kinds, archived=False).order_by("key") if uses(obj)
    ]


def visible_config(actor, obj):
    """The same reading rule as live configuration, for an item that may be archived."""
    return readable(
        actor,
        Resource(
            household_id=obj.household_id, kind=obj.kind, key=obj.key, body=obj.body, owner_id=obj.owner_id
        ),
    )


def archived_items(actor, limit=100):
    """What this person removed or can bring back, newest first."""
    if actor.role == "viewer":
        return {"items": [], "truncated": False}
    kinds = ["record", *CONFIG_KINDS] if adult(actor) else ["record"]
    live = {t.key: t for t in resources(actor).filter(kind="type", archived=False) if readable(actor, t)}
    output = []
    for obj in (
        resources(actor)
        .filter(archived=True, kind__in=kinds)
        .order_by("-updated_at")
        .iterator(chunk_size=200)
    ):
        if len(output) == limit:
            return {"items": output, "truncated": True}
        item = {"kind": obj.kind, "key": obj.key, "removed_at": obj.updated_at.isoformat(), "needs": []}
        if obj.kind == "record":
            typ = live.get(obj.body["type_key"])
            # The scopes require_write checks, without one query per row.
            if typ is None or not all(
                scope_allows(scope, actor, obj.owner_id)
                for scope in (obj.body["visibility"], typ.body["policy"]["write"])
            ):
                continue
            data = serialize(actor, obj, record_type=typ)["body"]["data"]
            title = data.get(typ.body["title_field"])
            output.append(
                {
                    **item,
                    "label": typ.body["label"] if title is None else str(title),
                    "in": typ.body["plural"],
                }
            )
            continue
        # A query has no name of its own; it returns with the page that shows it.
        if obj.kind == "query" or obj.kind in ("type", "page") and not visible_config(actor, obj):
            continue
        item["needs"] = [
            {"kind": need.kind, "key": need.key, "label": label_of(need)}
            for need in missing_parts(actor, obj)
        ]
        output.append({**item, "label": label_of(obj), "in": ""})
    return {"items": output, "truncated": False}


def binding_seen(actor, obj):
    """This person may read the collections, and for a query the fields, that the item is built on."""
    if obj.kind not in ("query", "relation", "workflow"):
        return True
    keys = {obj.body.get(part) for part in ("type_key", "from_type", "to_type")} - {None}
    types = {t.key: t for t in resources(actor).filter(kind="type", key__in=keys, archived=False)}
    if any(key not in types or not readable(actor, types[key]) for key in keys):
        return False
    if obj.kind != "query":
        return True
    typ, used = types[obj.body["type_key"]], query_fields(Query.model_validate(obj.body))
    return all(field_visible(actor, f, typ.owner_id) for f in typ.body["fields"] if f["key"] in used)


def check_free(actor, kind, key):
    """A technical key can already belong to something this person may not see. Never replace that."""
    obj = resources(actor).filter(kind=kind, key=key, archived=False).first()
    if obj and not (readable(actor, obj) and binding_seen(actor, obj)):
        fail("already_exists", "Resource key is already in use", 409)


def missing_parts(actor, obj):
    """Removed items that must come back before this one, in restoring order."""
    body = obj.body
    if obj.kind == "page":
        keys = {c["query_key"] for c in body["components"] if c.get("query_key")}
        queries = list(resources(actor).filter(kind="query", key__in=keys))
        types = {q.body["type_key"] for q in queries} | {c.get("type_key") for c in body["components"]}
        needed = [q for q in queries if q.archived]
    else:
        types = linked_types(obj) if obj.kind == "type" else set()
        types |= {body.get(name) for name in ("type_key", "from_type", "to_type")}
        needed = []
    return [*removed_types(actor, types - {None}), *needed]


def removed_types(actor, keys, path=()):
    """These collections if they were removed, each after the ones its own fields point to."""
    found = []
    for typ in resources(actor).filter(kind="type", key__in=keys, archived=True).order_by("key"):
        if typ.key in path:
            continue
        for item in (*removed_types(actor, linked_types(typ), (*path, typ.key)), typ):
            if all(item.key != other.key for other in found):
                found.append(item)
    return found


def apply_config_op(actor, op, changes):
    obj = get_resource(actor, op.kind, op.key, archived=True)
    if op.kind in ("type", "page") and not visible_config(actor, obj):
        fail("not_found", "Resource not found or unavailable", 404)
    require_write(actor, obj)
    if op.op == "config.archive":
        if op.kind in ("query", "workflow"):
            require_read(actor, get_resource(actor, "type", obj.body["type_key"]))
        users = dependents(actor, op.kind, op.key)
        if users:
            # Someone's private page can block removal. Say so without naming it.
            named = [label_of(user) for user in users if user.kind != "query" and readable(actor, user)]
            unnamed = sum(not readable(actor, user) for user in users)
            names = ", ".join(named) or "saved queries"
            refuse(
                "config_in_use",
                f"Still used by {names}" + (f" and {unnamed} you cannot see" if unnamed else ""),
                names=names,
                hidden=unnamed,
            )
        write_resource(actor, op.kind, op.key, obj.body, changes, archived=True)
        return
    try:
        if op.kind == "query":
            validate_query(actor, Query.model_validate(obj.body))
        elif op.kind == "page":
            check_page(actor, PageDef.model_validate(obj.body))
        elif op.kind == "workflow":
            check_workflow(actor, WorkflowDef.model_validate(obj.body))
        elif op.kind == "relation":
            for key in (obj.body["from_type"], obj.body["to_type"]):
                require_read(actor, get_resource(actor, "type", key))
        elif op.kind == "type":
            for key in linked_types(obj):
                get_resource(actor, "type", key)
    except KernelError:
        refuse("config_needs_other", "Bring back the collection it uses first")
    write_resource(actor, op.kind, op.key, obj.body, changes)
