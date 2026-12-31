"""What one person sees of a shared page, and how saving it keeps the rest."""

import copy

from pydantic import ValidationError

from household_sdk.contracts import PageDef, Query, TypeDef

from .kernel import (
    KernelError,
    digest,
    fail,
    field_visible,
    get_resource,
    readable,
    require_read,
    resources,
    validate_query,
)
from .queries import query_fields

QUERY_FILTERS = 8


def shown_component(actor, component, cloud=False):
    """The block as this person sees it, or None when it shows something they may not read.

    With `cloud`, sealed data counts as something that may not be read.
    """
    c = copy.deepcopy(component)
    try:
        type_key = c.get("type_key")
        if c.get("query_key"):
            q = get_resource(actor, "query", c["query_key"])
            query = Query.model_validate(q.body)
            if uses_sealed(validate_query(actor, query), query_fields(query)) and cloud:
                return None
            type_key = q.body["type_key"]
        if type_key:
            typ = get_resource(actor, "type", type_key)
            if not readable(actor, typ, cloud):
                return None
            allowed = {f["key"] for f in typ.body["fields"] if field_visible(actor, f, typ.owner_id, cloud)}
            if c["kind"] == "agenda" and c["fields"][0] not in allowed:
                return None
            c["fields"] = [f for f in c["fields"] if f in allowed]
        return c
    except KernelError:
        return None


def without_lone_rails(components):
    """A swipe strip needs two blocks; a single survivor is an ordinary block."""
    rails = [c.get("rail") for c in components]
    return [{**c, "rail": None} if c.get("rail") and rails.count(c["rail"]) < 2 else c for c in components]


def uses_sealed(typ, keys):
    return any(f["key"] in keys and f.get("sealed") for f in typ.body["fields"])


def shown_components(actor, components, cloud=False):
    return without_lone_rails([c for c in (shown_component(actor, c, cloud) for c in components) if c])


def weave(old, new, unseen, name=lambda item: item["key"]):
    """Put items this person was never shown back after the neighbour they followed."""
    result, before = list(new), None
    for item in old:
        names = [name(other) for other in result]
        if name(item) in unseen:
            result.insert(names.index(before) + 1 if before in names else 0, item)
            before = name(item)
        elif name(item) in names:
            before = name(item)
    return result


def checked(model, body):
    try:
        return model.model_validate(body)
    except ValidationError:
        fail(
            "unseen_limit",
            "This also holds parts you cannot see, and together they are too many. Remove something first",
            422,
        )


def exists(actor, component):
    """The block still has its data, so not seeing it can only mean not being allowed to."""
    type_key = component.get("type_key")
    if component.get("query_key"):
        query = resources(actor).filter(kind="query", key=component["query_key"], archived=False).first()
        if query is None:
            return False
        type_key = query.body["type_key"]
    return resources(actor).filter(kind="type", key=type_key, archived=False).exists()


def keep_unseen_blocks(actor, old, definition: PageDef):
    """Saving a shared page never erases what this editor was not shown."""
    before = {c["key"]: c for c in old["components"]}
    shown = {c["key"]: c for c in shown_components(actor, old["components"])}
    unseen = {key for key, c in before.items() if key not in shown and exists(actor, c)}
    body = definition.model_dump()
    taken = before.keys() | {c["key"] for c in body["components"]}
    for c in body["components"]:
        if c["key"] in unseen:
            # The editor could not know this key, so theirs is a new block.
            number = 2
            while f"{c['key'][:58]}_{number}" in taken:
                number += 1
            c["key"] = f"{c['key'][:58]}_{number}"
            taken = taken | {c["key"]}
            continue
        known = shown.get(c["key"])
        whole = before.get(c["key"])
        if known is None or any(c[part] != whole.get(part) for part in ("kind", "type_key", "query_key")):
            continue
        if c["rail"] is None and known.get("rail") is None:
            c["rail"] = whole.get("rail")
        if c["fields"] == known["fields"]:
            c["fields"] = whole["fields"]
            continue
        hidden = set(whole["fields"]) - set(known["fields"])
        fields = weave(whole["fields"], c["fields"], hidden, name=str)
        # An empty list means every field, so there is nothing to put back.
        if c["fields"] and len(fields) <= (2 if c["kind"] == "list" else 12):
            c["fields"] = fields
    body["components"] = without_lone_rails(weave(old["components"], body["components"], unseen))
    return checked(PageDef, body)


def keep_unseen_fields(actor, old, definition: TypeDef):
    """The same for a collection: a private field stays when somebody else edits the others."""
    unseen = {f["key"] for f in old.body["fields"] if not field_visible(actor, f, old.owner_id)}
    if not unseen:
        return definition
    body = definition.model_dump()
    if unseen & {f["key"] for f in body["fields"]}:
        fail("already_exists", "Choose another key for this field", 409)
    body["fields"] = weave(old.body["fields"], body["fields"], unseen)
    return checked(TypeDef, body)


def view_key(actor, page_key):
    """One view per person and page. The page key may already use the whole length."""
    return f"v{actor.id}_{digest(page_key)[:32]}"


def arrange_page(actor, op, changes):
    from .kernel import write_resource

    page = get_resource(actor, "page", op.key)
    require_read(actor, page)
    shown = {c["key"]: c for c in shown_components(actor, page.body["components"])}
    for item in op.components:
        block = shown.get(item.key)
        if block is None:
            fail("unknown_block", "The page changed. Open it again and arrange it once more", 409)
        if not item.where:
            continue
        if block["kind"] in ("text", "form"):
            fail("invalid_page", "Only blocks that show entries can be filtered", 422)
        saved = get_resource(actor, "query", block["query_key"]).body if block["query_key"] else {}
        if len(saved.get("where", [])) + len(item.where) > QUERY_FILTERS:
            fail("filter_limit", f"A block can use at most {QUERY_FILTERS} filters in total", 422)
        type_key = saved.get("type_key") or block["type_key"]
        validate_query(actor, Query(type_key=type_key, where=item.where))
    body = {"page_key": op.key, "components": [item.model_dump() for item in op.components]}
    write_resource(actor, "view", view_key(actor, op.key), body, changes, archived=not op.components)
