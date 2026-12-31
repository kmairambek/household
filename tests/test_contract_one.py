"""Contract 1.0: what families saved before it keeps working, and later versions only add to it."""

import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection
from pydantic import ValidationError
from test_kernel import apply, record

from household.kernel import describe, query_rows, undo
from household.models import ChangeSet, Resource
from household_sdk.contracts import ChangeRequest, Query, UndoRequest

ROOT = Path(__file__).resolve().parents[1]
FROZEN = json.loads((ROOT / "contracts/household.v1.0.schema.json").read_text())
OLD_QUERY = {
    "type_key": "note",
    "where": [],
    "order_by": None,
    "descending": False,
    "limit": 100,
    "aggregate": "sum",
    "aggregate_field": "amount",
    "period": "current_month",
    "date_field": "day",
    "group_by_day": True,
}
NEW_QUERY = {
    "type_key": "note",
    "aggregate": "sum",
    "aggregate_field": "amount",
    "period": {"kind": "this_month", "field": "day"},
    "group_by": {"field": "day", "bucket": "day"},
}


def upgrade():
    migration = import_module("household.migrations.0018_contract_one")
    migration.forwards(apps, SimpleNamespace(connection=connection))


def saved(kind, key):
    return Resource.objects.get(kind=kind, key=key).body


@pytest.fixture
def before_one(owner):
    """A page as version 0.2 saved it, then changed once, so the old words are in the history too."""
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "day", "label": "Day", "kind": "date"},
        {"key": "amount", "label": "Amount", "kind": "number"},
    ]
    policy = {"read": "household", "write": "household"}
    definition = {
        "label": "Note",
        "plural": "Notes",
        "title_field": "title",
        "policy": policy,
        "fields": fields,
    }

    def page(title):
        chart = {
            "key": "days",
            "kind": "chart",
            "title": "Days",
            "query_key": "days",
            "chart": {"type": "bar"},
        }
        text = {"key": "hello", "kind": "text", "title": "Hello", "text": "Welcome"}
        body = {"title": title, "components": [chart, text]}
        return {"op": "ui.put_page", "key": "home", "definition": body}

    apply(owner, [{"op": "schema.put_type", "key": "note", "definition": definition}, record()])
    apply(owner, [{"op": "query.save", "key": "days", "definition": NEW_QUERY}, page("First")])
    second = apply(owner, [page("Second")])

    def old(kind, body):
        if kind == "query":
            return OLD_QUERY
        if kind == "page":
            blocks = [
                {**{k: v for k, v in b.items() if k != "chart"}, "kind": "daily_totals"}
                if b["kind"] == "chart"
                else b
                for b in body["components"]
            ]
            return {**body, "components": blocks}
        return body

    for item in Resource.objects.filter(kind__in=("query", "page")):
        Resource.objects.filter(pk=item.pk).update(body=old(item.kind, item.body))
    for change in ChangeSet.objects.all():
        changes = [
            {**c, **{s: {**c[s], "body": old(c["kind"], c[s]["body"])} for s in ("before", "after") if c[s]}}
            for c in change.changes
        ]
        ChangeSet.objects.filter(pk=change.pk).update(changes=changes)
    return second


def test_saved_pages_queries_and_their_history_use_todays_words(owner, before_one):
    others = dict(Resource.objects.exclude(kind__in=("query", "page")).values_list("key", "body"))
    upgrade()
    assert Query.model_validate(saved("query", "days")) == Query.model_validate(NEW_QUERY)
    chart, text = saved("page", "home")["components"]
    assert (chart["kind"], chart["chart"]["type"], text["text"]) == ("chart", "bar", "Welcome")
    assert dict(Resource.objects.exclude(kind__in=("query", "page")).values_list("key", "body")) == others
    query_rows(owner, Query.model_validate(saved("query", "days")))
    owner.household.refresh_from_db()
    request = UndoRequest(expected_version=owner.household.version, idempotency_key="undo-after-one")
    undo(owner, before_one["id"], request)
    page = saved("page", "home")
    assert page["title"] == "First" and page["components"][0]["kind"] == "chart"
    assert "daily_totals" not in json.dumps(describe(owner), default=str)
    after = list(ChangeSet.objects.order_by("version").values_list("changes", flat=True))
    upgrade()  # A second run changes nothing.
    assert list(ChangeSet.objects.order_by("version").values_list("changes", flat=True)) == after


def test_the_old_words_are_refused():
    with pytest.raises(ValidationError):
        Query.model_validate(OLD_QUERY)


BOUNDS = [
    ("maxLength", 1),
    ("maxItems", 1),
    ("maximum", 1),
    ("minLength", -1),
    ("minItems", -1),
    ("minimum", -1),
]


def broken(old, new, old_root, new_root, path="", seen=()):
    """Where something that fits `old` might not fit `new`, or might mean something else."""

    def follow(schema, root):
        return root["$defs"][schema["$ref"].split("/")[-1]] if "$ref" in schema else schema

    if "$ref" in old:
        if old["$ref"] in seen:
            return []
        seen = (*seen, old["$ref"])
    old, new = follow(old, old_root), follow(new, new_root)

    def within(a, b, step):
        return broken(a, b, old_root, new_root, f"{path}/{step}", seen)

    found = []
    for union in ("anyOf", "oneOf"):
        if union in old:
            choices = new.get(union, [new])
            for n, choice in enumerate(old[union]):
                name = choice.get("$ref", str(n)).split("/")[-1]
                if all(within(choice, candidate, name) for candidate in choices):
                    found.append(f"{path}/{name}")
            return found
    if union := new.get("anyOf") or new.get("oneOf"):
        return [] if any(not within(old, choice, "") for choice in union) else [path]
    if "type" in new and old.get("type") != new["type"]:
        return [f"{path}: type"]
    values = [old["const"]] if "const" in old else old.get("enum")
    allowed = [new["const"]] if "const" in new else new.get("enum")
    if allowed is not None and not set(values or [None]) <= set(allowed):
        found.append(f"{path}: values")
    found += [
        f"{path}: {name}"
        for name, sign in BOUNDS
        if name in new and (name not in old or sign * (new[name] - old[name]) < 0)
    ]
    if new.get("pattern") not in (None, old.get("pattern")):
        found.append(f"{path}: pattern")
    if set(new.get("required", [])) - set(old.get("required", [])):
        found.append(f"{path}: required")
    for name, schema in old.get("properties", {}).items():
        if name not in new.get("properties", {}):
            found.append(f"{path}/{name}")
            continue
        after = new["properties"][name]
        if "default" in schema and schema["default"] != after.get("default"):
            found.append(f"{path}/{name}: default")
        found += within(schema, after, name)
    if "items" in old and "items" in new:
        found += within(old["items"], new["items"], "[]")
    return found


def test_whatever_was_valid_in_one_stays_valid_and_means_the_same():
    """Never edit the frozen file. A change that cannot pass this is a new contract, household.v2."""
    today = ChangeRequest.model_json_schema()
    assert broken(FROZEN, today, FROZEN, today) == []


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("a value is gone", lambda d: d["Component"]["properties"]["kind"]["enum"].remove("gallery")),
        ("a part is gone", lambda d: d["PageDef"]["properties"].pop("icon")),
        ("a new part is required", lambda d: d["PageDef"]["required"].append("icon")),
        ("a limit is lower", lambda d: d["PageDef"]["properties"]["components"].update(maxItems=5)),
        ("a limit is new", lambda d: d["Query"]["properties"]["where"].update(minItems=1)),
        ("a default differs", lambda d: d["Query"]["properties"]["limit"].update(default=50)),
        (
            "an operation is gone",
            lambda d: d["ChangeRequest"]["properties"]["operations"]["items"]["oneOf"].pop(),
        ),
    ],
)
def test_the_freeze_notices(name, change):
    later = json.loads(json.dumps(FROZEN))
    change({**later["$defs"], "ChangeRequest": later})
    assert broken(FROZEN, later, FROZEN, later), name


def test_the_freeze_allows_additions():
    later = json.loads(json.dumps(FROZEN))
    later["$defs"]["Component"]["properties"]["kind"]["enum"].append("map")
    later["$defs"]["PageDef"]["properties"]["subtitle"] = {"type": "string", "default": ""}
    later["$defs"]["PageDef"]["properties"]["components"]["maxItems"] = 40
    assert broken(FROZEN, later, FROZEN, later) == []
