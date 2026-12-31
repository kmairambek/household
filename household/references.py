"""People and other entries that an entry points to.

A title is shown only when its reader may read that other entry. Otherwise they learn that something is
there, and nothing more.
"""

import re

from .kernel import fail, field_visible, readable, resources, scope_allows
from .models import Member

MEMBER = re.compile(r"member_(\d{1,18})")


def member_key(member):
    return f"member_{member.pk}"


def person_name(member):
    # Deleting an account removes the name. The household keeps its entries.
    gone = not member.user.is_active and member.user.username.startswith("deleted-")
    return "" if gone else member.user.first_name or member.user.username


def members(actor, named=True):
    """Everyone who is or was in this household. Without `named`, nothing says who they are."""
    found = Member.objects.filter(household_id=actor.household_id).select_related("user").order_by("id")[:200]
    active = [(m, m.is_active and m.user.is_active) for m in found]
    if not named:
        return [{"key": member_key(m), "you": m.pk == actor.pk} for m, here in active if here]
    return [
        {"key": member_key(m), "name": person_name(m), "role": m.role, "is_active": here}
        for m, here in active
    ]


def title_of(typ, row):
    value = row.body["data"].get(typ.body["title_field"])
    return typ.body["label"] if value in (None, "") else str(value)


def titles(actor, type_key, keys=None, cloud=False):
    """What this person calls the entries of one collection, by key. Entries they may not read are absent."""
    typ = resources(actor).filter(kind="type", key=type_key, archived=False).first()
    if typ is None or not readable(actor, typ, cloud):
        return {}
    field = next(f for f in typ.body["fields"] if f["key"] == typ.body["title_field"])
    rows = resources(actor).filter(kind="record", archived=False, body__type_key=type_key)
    if keys is not None:
        rows = rows.filter(key__in=keys)
    return {
        row.key: title_of(typ, row) if field_visible(actor, field, row.owner_id, cloud) else typ.body["label"]
        for row in rows
        if scope_allows(row.body["visibility"], actor, row.owner_id)
    }


def add_titles(actor, typ, items, cloud=False):
    """Name the files and entries these items point to, and take out links their reader may not follow."""
    if not cloud:
        from .attachments import add_files

        add_files(actor, typ, items)
    for field in typ.body["fields"]:
        if field["kind"] != "record":
            continue
        name = field["key"]
        keys = {item["body"]["data"].get(name) for item in items} - {None}
        if not keys:
            continue
        known = titles(actor, field["type_key"], keys, cloud)
        for item in items:
            key = item["body"]["data"].get(name)
            if key in known:
                item.setdefault("titles", {})[name] = known[key]
            elif key is not None:
                del item["body"]["data"][name]
                item.setdefault("unseen", []).append(name)
    return items


def check_references(actor, typ, data, changed, known=None):
    """A newly chosen person is in the household, and a newly chosen entry is one this person can read.

    `known` holds the possible choices by field when many entries are checked together.
    """
    for field in typ.body["fields"]:
        value = data.get(field["key"])
        if value is None or field["key"] not in changed:
            continue
        params = {"field": field["label"]}
        if known is not None and value in known.get(field["key"], ()):
            continue
        if field["kind"] == "member":
            pk = int(MEMBER.fullmatch(value)[1])
            if not Member.objects.filter(
                pk=pk, household_id=actor.household_id, is_active=True, user__is_active=True
            ).exists():
                fail(
                    "unknown_member", f"Choose someone from this household for {field['label']}", 422, params
                )
        # One answer for missing, removed and private entries, so nobody can probe for them.
        if field["kind"] == "record" and value not in titles(actor, field["type_key"], {value}):
            fail("unknown_entry", f"Choose an entry you can see for {field['label']}", 422, params)


def same(a, b):
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def choices(actor, field, cloud=False):
    """Every person or entry this field can point to, named as this person knows them."""
    if field["kind"] == "record":
        return titles(actor, field["type_key"], cloud=cloud)
    return {m["key"]: m.get("name") or m["key"] for m in members(actor, not cloud)}


def find(field, known, text):
    """The key of the one choice with this name, for text written by hand or by the local model."""
    if text in known:
        return text
    found = [key for key, name in known.items() if same(name, text)]
    if len(found) == 1:
        return found[0]
    params = {"field": field["label"], "name": text[:100]}
    if found:
        fail(
            "several_matches",
            f"Several are called {text[:100]}. Rename one for {field['label']}",
            422,
            params,
        )
    fail("no_match", f"Nothing you can see is called {text[:100]} for {field['label']}", 422, params)


def resolve_names(actor, operations=(), queries=()):
    """Turn the names a model wrote into the keys they stand for. It never has to copy a key by hand."""
    types = {t.key: t for t in resources(actor).filter(kind="type", archived=False)}
    known, added = {}, {}

    def key_for(field, value):
        if not isinstance(value, str) or not value.strip():
            return value
        name = (field["kind"], field.get("type_key"))
        if name not in known:
            known[name] = choices(actor, field)
        return find(field, {**known[name], **added.get(field.get("type_key"), {})}, value)

    def pointing(definition):
        return {f["key"]: f for f in definition["fields"] if f["kind"] in ("member", "record")}

    def in_query(query):
        typ = types.get(query.type_key)
        fields = pointing(typ.body) if typ and readable(actor, typ) else {}
        for pred in query.where:
            if pred.field in fields and pred.op in ("eq", "ne"):
                pred.value = key_for(fields[pred.field], pred.value)
            elif pred.field in fields and pred.op == "in":
                pred.value = [key_for(fields[pred.field], value) for value in pred.value]

    for op in operations:
        if op.op == "query.save":
            in_query(op.definition)
        if op.op not in ("records.create", "records.update"):
            continue
        type_key = getattr(op, "type_key", None)
        if type_key is None:
            row = resources(actor).filter(kind="record", key=op.key).first()
            type_key = row.body["type_key"] if row else None
        typ = types.get(type_key)
        if typ is None or not readable(actor, typ):
            continue
        for name, field in pointing(typ.body).items():
            if name in op.data:
                op.data[name] = key_for(field, op.data[name])
        title = op.data.get(typ.body["title_field"])
        if op.op == "records.create" and isinstance(title, str) and title:
            added.setdefault(type_key, {})[op.key] = title
    for query in queries:
        in_query(query)


def with_names(actor, typ, rows, cloud=False):
    """Rows as a model reads them: names and titles instead of keys. Outside this server, people have none."""
    people = {} if cloud else {m["key"]: m["name"] for m in members(actor)}
    for row in rows:
        data = row["body"]["data"]
        data.update(row.pop("titles", {}))
        # Files stay between people, whichever model reads the rest.
        row.pop("files", None)
        for field in typ.body["fields"]:
            if field["kind"] == "file":
                data.pop(field["key"], None)
            if field["kind"] == "member" and data.get(field["key"]):
                data[field["key"]] = people.get(data[field["key"]]) or data[field["key"]]
    return rows


def say_names(actor, text):
    """A model outside this server knows people only by key. Put their names into what it said."""
    if not MEMBER.search(text):
        return text
    people = {m["key"]: m["name"] for m in members(actor)}
    return re.sub(rf"\b{MEMBER.pattern}\b", lambda found: people.get(found[0]) or found[0], text)


def people_for_model(actor, message, cloud=False):
    """Who can be chosen. Outside this server a name appears only when the person's own message used it."""
    people = [m for m in members(actor) if m["is_active"]]
    names = [m["name"].casefold() for m in people]
    result = []
    for m in people:
        name = m["name"] if m["name"] and names.count(m["name"].casefold()) == 1 else m["key"]
        said = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", message, re.IGNORECASE)
        item = {"name": m["key"] if cloud else name}
        if cloud and said and name != m["key"]:
            item["called"] = name
        if m["key"] == member_key(actor):
            item["you"] = True
        result.append(item)
    return result


def check_target(actor, field, reading):
    """Set who can see a field that points to another collection. Never wider than that collection.

    `reading` is who can read the collection that holds the field.
    """
    target = resources(actor).filter(kind="type", key=field["type_key"], archived=False).first()
    if target is None or not readable(actor, target):
        fail(
            "unknown_collection",
            f"Choose a collection you can see for {field['label']}",
            422,
            {"field": field["label"]},
        )
    policy = target.body["policy"]
    if policy["read"] == "private" and reading != "private":
        fail(
            "private_target",
            f"Only you can see {target.body['plural']}, so a shared collection cannot point to it",
            422,
            {"collection": target.body["plural"]},
        )
    if policy["read"] == "adults" and field["read"] == "household" and reading == "household":
        field["read"] = "adults"
    # A sealed collection never leaves the server, and neither does the fact that something points to it.
    field["sealed"] = field["sealed"] or policy["sealed"]
