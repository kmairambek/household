"""People, linked entries, tags, web addresses and bounded numbers, wherever a value is used."""

import csv
import io
import json
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from test_kernel import apply, member

from household.agent import run_turn
from household.configuration import archived_items
from household.data_tools import ImportInput, export_rows, import_rows, record_detail, search_rows
from household.kernel import KernelError, describe, query_rows, undo
from household.models import Household, Resource
from household.query_sql import UNSEEN
from household.references import member_key, say_names
from household_sdk.contracts import FieldDef, Query, TypeDef, UndoRequest

TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}


def collection(key, *fields, read="household", write="household", sealed=False, **extra):
    return {
        "op": "schema.put_type",
        "key": key,
        "definition": {
            "label": key.capitalize(),
            "plural": key.capitalize() + "s",
            "title_field": "title",
            "fields": [TITLE, *fields],
            "policy": {"read": read, "write": write, "sealed": sealed},
            **extra,
        },
    }


def field(kind, key=None, **extra):
    return {"key": key or kind, "label": (key or kind).capitalize(), "kind": kind, **extra}


def entry(type_key, key, title=None, visibility="household", **data):
    data = {"title": title or key, **data}
    return {
        "op": "records.create",
        "key": key,
        "type_key": type_key,
        "data": data,
        "visibility": visibility,
    }


def change(key, **data):
    return {"op": "records.update", "key": key, "data": data}


def refused(code, action, *arguments, **named):
    with pytest.raises(KernelError) as error:
        action(*arguments, **named)
    assert error.value.code == code, error.value.message
    return error.value


def titles(actor, **query):
    return [row["body"]["data"]["title"] for row in query_rows(actor, Query(**query))["rows"]]


def where(name, op, value=None):
    return {"where": [{"field": name, "op": op, "value": value}]}


@pytest.fixture
def shelf(owner):
    """Two unrelated uses at once: things people own, and who looks after them."""
    second = member(owner, "adult")
    second.user.first_name = "Robin"
    second.user.save()
    apply(
        owner,
        [
            collection("place"),
            collection(
                "thing",
                field("tags"),
                field("link"),
                field("member"),
                field("record", type_key="place"),
                field("number", min=1, max=5),
            ),
            entry("place", "loft", "Loft"),
            entry("place", "attic", "attic"),
            entry("place", "safe", "Secret safe", visibility="private"),
        ],
    )
    return second


@pytest.mark.parametrize(
    "extra",
    [
        {"kind": "record"},
        {"kind": "text", "type_key": "place"},
        {"kind": "text", "min": 1},
        {"kind": "number", "min": 5, "max": 5},
    ],
)
def test_settings_belong_to_their_kind(extra):
    with pytest.raises(ValidationError):
        FieldDef(key="value", label="Value", **extra)


@pytest.mark.parametrize("kind", ["member", "record", "tags"])
def test_an_entry_is_named_by_its_own_words(kind):
    named = {
        "key": "title",
        "label": "Title",
        "kind": kind,
        "type_key": "place" if kind == "record" else None,
    }
    with pytest.raises(ValidationError, match="title field"):
        TypeDef(label="A", plural="B", title_field="title", fields=[FieldDef(**named)])


@pytest.mark.parametrize(
    "data",
    [
        {"tags": []},
        {"tags": ["one", "One"]},
        {"tags": ["one, two"]},
        {"tags": [" one"]},
        {"tags": "one"},
        {"link": "http://example.org"},
        {"link": "javascript:alert(1)"},
        {"link": "https://user:word@example.org/"},
        {"link": "https://example.org/a b"},
        {"link": "https://"},
        {"member": "Robin"},
        {"record": "../loft"},
        {"number": 6},
        {"number": 0.5},
    ],
)
def test_values_that_do_not_fit(owner, shelf, data):
    code = "out_of_range" if "number" in data else "invalid_record"
    refused(code, apply, owner, [entry("thing", "wrong", **data)])
    assert not Resource.objects.filter(key="wrong").exists()


def test_values_are_kept_as_given(owner, shelf):
    data = {
        "tags": ["Old", "two words"],
        "link": "https://nas.local:8443/lamp?id=1#top",
        "member": member_key(shelf),
        "record": "loft",
        "number": 5,
    }
    apply(owner, [entry("thing", "lamp", **data)])
    row = record_detail(shelf, "lamp")["record"]
    assert row["body"]["data"] == {"title": "lamp", **data}
    assert row["titles"] == {"record": "Loft"} and "unseen" not in row


def test_only_people_of_this_household_can_be_chosen(owner, shelf, another_home):
    refused("unknown_member", apply, owner, [entry("thing", "lamp", member=member_key(another_home))])
    apply(owner, [entry("thing", "lamp", member=member_key(shelf))])
    shelf.is_active = False
    shelf.save()
    # The entry stays as it is, and other parts of it can still change.
    apply(owner, [change("lamp", title="Brass lamp", member=member_key(shelf))])
    refused("unknown_member", apply, owner, [entry("thing", "chair", member=member_key(shelf))])
    known = {m["key"]: m for m in describe(owner)["members"]}
    assert known[member_key(shelf)] == {
        "key": member_key(shelf),
        "name": "Robin",
        "role": "adult",
        "is_active": False,
    }


def test_a_title_is_shown_only_to_those_who_may_read_that_entry(owner, shelf):
    apply(owner, [entry("thing", "ring", record="safe"), entry("thing", "lamp", record="loft")])
    seen = record_detail(shelf, "ring")["record"]
    assert seen["unseen"] == ["record"] and "record" not in seen["body"]["data"] and "titles" not in seen
    for use in (
        query_rows(shelf, Query(type_key="thing")),
        query_rows(shelf, Query(type_key="thing", aggregate="count", group_by={"field": "record"})),
        export_rows(shelf, "thing"),
        search_rows(shelf, "ring"),
    ):
        assert "Secret" not in json.dumps(use) and '"safe"' not in json.dumps(use)
    assert search_rows(shelf, "secret safe")["items"] == []
    # Guessing the key or the title finds nothing, and the link does not look empty.
    assert titles(shelf, type_key="thing", **where("record", "eq", "safe")) == []
    assert titles(shelf, type_key="thing", **where("record", "contains", "secret")) == []
    assert titles(shelf, type_key="thing", **where("record", "is_empty", True)) == []
    groups = query_rows(shelf, Query(type_key="thing", aggregate="count", group_by={"field": "record"}))
    assert {(g["key"], g["label"]) for g in groups["groups"]} == {('"loft"', "Loft"), (UNSEEN, "")}
    missing = refused("unknown_entry", apply, shelf, [entry("thing", "x", record="nothing")])
    private = refused("unknown_entry", apply, shelf, [entry("thing", "x", record="safe")])
    assert missing.message == private.message
    # Saving other parts keeps the link this person cannot see.
    apply(shelf, [change("ring", title="Gold ring")])
    assert record_detail(owner, "ring")["record"]["titles"] == {"record": "Secret safe"}


def test_a_link_outlives_the_entry_it_points_to(owner, shelf):
    first = apply(owner, [entry("thing", "lamp", record="loft")])
    moved = apply(owner, [change("lamp", record="attic")])
    apply(owner, [{"op": "records.archive", "key": "loft"}])
    refused("unknown_entry", apply, owner, [entry("thing", "chair", record="loft")])
    undo(owner, moved["id"], UndoRequest(expected_version=first["version"] + 2, idempotency_key="undo-move"))
    assert record_detail(owner, "lamp")["record"]["unseen"] == ["record"]
    apply(owner, [change("lamp", title="Lamp", record="loft")])
    apply(owner, [{"op": "records.restore", "key": "loft"}])
    assert record_detail(owner, "lamp")["record"]["titles"] == {"record": "Loft"}


def test_a_new_entry_can_be_linked_in_the_same_change(owner, shelf):
    apply(owner, [entry("place", "cellar", "Cellar"), entry("thing", "wine", record="cellar")])
    assert record_detail(owner, "wine")["record"]["titles"] == {"record": "Cellar"}


def test_who_sees_a_linked_field_is_never_wider_than_its_collection(owner):
    child = member(owner)
    apply(
        owner,
        [
            collection("letter", read="adults", write="adults"),
            collection("diary", read="private", write="private"),
            collection("vault", sealed=True),
        ],
    )
    refused("private_target", apply, owner, [collection("task", field("record", "about", type_key="diary"))])
    task = collection(
        "task", field("record", "about", type_key="letter"), field("record", "kept", type_key="vault")
    )
    apply(owner, [task])
    # Saving the same definition again is not a change of who can see it.
    apply(owner, [task])
    fields = {f["key"]: f for f in Resource.objects.get(kind="type", key="task").body["fields"]}
    assert fields["about"]["read"] == "adults" and fields["kept"]["sealed"] is True
    shown = next(r for r in describe(child)["resources"] if r["key"] == "task")
    assert {f["key"] for f in shown["body"]["fields"]} == {"title", "kept"}
    assert "vault" not in json.dumps(describe(owner, cloud=True, layouts=True))
    apply(
        owner,
        [collection("thought", field("record", "about", type_key="diary"), read="private", write="private")],
    )


def test_limits_can_only_change_around_saved_values(owner, shelf):
    def limits(**extra):
        apply(owner, [collection("thing", *others, field("number", **extra))])

    others = [
        f for f in Resource.objects.get(key="thing").body["fields"] if f["kind"] not in ("text", "number")
    ]
    apply(owner, [entry("thing", "good", number=5), {"op": "records.archive", "key": "good"}])
    error = refused("limit_in_use", limits, min=1, max=4)
    assert error.params == {"field": "Number", "values": "5"}
    limits(min=0, max=10)
    limits()
    change_ = apply(owner, [entry("thing", "best", number=40)])
    wide = Household.objects.get(pk=owner.household_id).version
    assert change_["version"] == wide


def test_a_collection_in_use_is_not_removed_and_both_come_back_in_order(owner, shelf):
    remove = [{"op": "config.archive", "kind": "type", "key": "place"}]
    error = refused("config_in_use", apply, owner, remove)
    assert error.params["names"] == "Things"
    fields = Resource.objects.get(key="thing").body["fields"][1:]
    hidden = [{**f, "hidden": f["kind"] == "record"} for f in fields]
    apply(owner, [collection("thing", *hidden), *remove])
    # The field would ask for a collection that is gone.
    refused("unknown_collection", apply, owner, [collection("thing", *fields)])
    apply(owner, [{"op": "config.restore", "kind": "type", "key": "place"}, collection("thing", *fields)])
    apply(owner, [{"op": "config.archive", "kind": "type", "key": "thing"}, *remove])
    needs = {item["key"]: item["needs"] for item in archived_items(owner)["items"]}
    assert [need["key"] for need in needs["thing"]] == ["place"]
    refused("config_needs_other", apply, owner, [{"op": "config.restore", "kind": "type", "key": "thing"}])


def test_a_collection_may_point_to_itself(owner):
    apply(owner, [collection("task", field("record", "part_of", type_key="task"))])
    apply(owner, [entry("task", "garden"), entry("task", "dig", part_of="garden")])
    assert titles(owner, type_key="task", **where("part_of", "contains", "gard")) == ["dig"]
    apply(owner, [{"op": "config.archive", "kind": "type", "key": "task"}])


def test_filters_sorting_and_groups(owner, shelf):
    me, them = member_key(owner), member_key(shelf)
    apply(
        owner,
        [
            entry(
                "thing", "a", tags=["Old", "heavy"], member=them, record="loft", link="https://shop.example/a"
            ),
            entry("thing", "b", tags=["old"], member=me, record="attic", number=2),
            entry("thing", "c", tags=["heavy", "blue"], member=me),
            entry("thing", "d"),
        ],
    )

    def found(*args):
        return titles(owner, type_key="thing", order_by="title", **where(*args))

    assert found("tags", "contains", "OLD") == found("tags", "eq", "old") == ["a", "b"]
    assert found("tags", "contains", "hea") == []
    assert found("tags", "in", ["old", "blue"]) == ["a", "b", "c"]
    assert found("tags", "ne", "old") == ["c", "d"]
    assert found("tags", "is_empty", True) == ["d"]
    assert found("member", "eq", me) == ["b", "c"]
    assert found("member", "in", [them, None]) == ["a", "d"]
    assert found("record", "eq", "loft") == found("record", "contains", "LO") == ["a"]
    assert found("record", "ne", "loft") == ["b", "c", "d"]
    assert found("link", "contains", "shop.") == ["a"]
    for bad in (
        ("member", "lt", me),
        ("member", "contains", "Rob"),
        ("record", "gt", "loft"),
        ("tags", "lte", "a"),
    ):
        refused("invalid_query", found, *bad)
    assert titles(owner, type_key="thing", order_by="record")[:2] == ["b", "a"]
    assert titles(owner, type_key="thing", order_by="member")[:3] == ["b", "c", "a"]

    def groups(name, **extra):
        query = Query(type_key="thing", aggregate="count", group_by={"field": name, **extra})
        return [(g["label"], g["value"]) for g in query_rows(owner, query)["groups"]]

    assert groups("member") == [("Alex", 2), ("Robin", 1), ("", 1)]
    assert groups("record") == [("", 2), ("attic", 1), ("Loft", 1)]
    # One entry counts under each of its tags, and once in what is left over.
    assert groups("tags") == [("heavy", 2), ("Old", 2), ("blue", 1), ("", 1)]
    assert groups("tags", top=1)[1] == ("Other", 4)
    refused("invalid_query", groups, "link")


def test_csv_uses_names_both_ways(owner, shelf):
    apply(owner, [entry("place", "sum", "=SUM(A1)")])
    text = (
        "title,tags,link,member,record,number\n"
        'Lamp,"old,  two words",https://example.org/,robin,LOFT,3\n'
        "Box,,,,'=SUM(A1),\n"
    )
    version = Household.objects.get(pk=owner.household_id).version

    def load(csv_text, key):
        return import_rows(
            owner, ImportInput(type_key="thing", csv=csv_text, expected_version=version, idempotency_key=key)
        )

    load(text, "csv-with-names")
    rows = list(csv.DictReader(io.StringIO(export_rows(owner, "thing")["csv"])))
    assert rows[0] == {
        "Title": "Lamp",
        "Tags": "old, two words",
        "Link": "https://example.org/",
        "Member": "Robin",
        "Record": "Loft",
        "Number": "3",
    }
    assert rows[1]["Record"] == "'=SUM(A1)"
    assert refused("no_match", load, "title,record\nX,Nowhere", "csv-unknown").params["name"] == "Nowhere"
    apply(owner, [entry("place", "loft_2", "loft")])
    refused("several_matches", load, "title,record\nX,Loft", "csv-several")


def test_search_looks_at_every_shown_value(owner, shelf):
    apply(
        owner,
        [
            entry("thing", "a", "Lamp", tags=["Heavy"], record="loft", member=member_key(shelf)),
            entry("thing", "b", "Heavy box", link="https://shop.example/box"),
        ],
    )

    def found(text, **extra):
        return [(i["record"]["key"], i["matched"]) for i in search_rows(owner, text, **extra)["items"]]

    assert found("heavy") == [("b", "title"), ("a", "tags")]
    assert found("shop.example") == [("b", "link")]
    assert found("robin") == [("a", "member")]
    assert found("loft") == [("loft", "title"), ("a", "record")]
    assert search_rows(owner, "heavy", limit=1)["truncated"] is True


@pytest.fixture
def model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "small-model"
    settings.AI_LOCAL_MODELS = ["small-model"]
    settings.AI_LOCAL_BASE_URL = "http://localhost:11434/v1"
    with patch("household.agent.call_model") as call:
        yield call


def answer(*operations, queries=(), reply="Done"):
    return json.dumps(
        {
            "summary": "Answer",
            "reply": reply,
            "operations": operations,
            "queries": list(queries),
            "limitation": "",
        }
    )


def test_the_assistant_writes_names_and_titles(owner, shelf, model):
    key = "agent_x_1"
    model.return_value = answer(
        entry("place", "agent_x_2", "Garage"),
        entry("thing", key, "Bike", member="robin", record="Garage", tags=["blue"]),
    )
    run_turn(owner, "Add a blue bike in the garage, Robin looks after it", "names-turn-key")
    prompt = model.call_args.args[0][1]["content"]
    assert json.loads(prompt)["application_context"]["members"] == [
        {"name": "Alex", "you": True},
        {"name": "Robin"},
    ]
    row = record_detail(owner, key)["record"]
    assert row["body"]["data"]["member"] == member_key(shelf)
    assert row["titles"] == {"record": "Garage"}

    model.side_effect = [
        answer(queries=[{"type_key": "thing", **where("member", "eq", "Robin")}], reply=""),
        answer(reply="One: the bike."),
    ]
    run_turn(owner, "What does Robin look after?", "names-read-key")
    results = json.loads(model.call_args.args[0][-1]["content"])["tool_results"]
    data = results[0]["result"]["rows"][0]["body"]["data"]
    assert (data["member"], data["record"]) == ("Robin", "Garage")


def test_a_wrong_name_is_corrected_once_and_then_nothing_is_saved(owner, shelf, model):
    model.return_value = answer(entry("thing", "agent_x_1", "Bike", member="Nobody"))
    refused("no_match", run_turn, owner, "Add a bike for Nobody", "wrong-name-key")
    assert model.call_count == 2
    assert "Nothing you can see is called Nobody" in model.call_args.args[0][-1]["content"]
    assert not Resource.objects.filter(kind="record", body__type_key="thing").exists()


def test_a_model_draft_only_keeps_settings_that_fit(owner, model):
    noise = {"options": ["a"], "type_key": "nowhere", "min": 0, "max": 0}
    model.return_value = json.dumps(
        {
            "summary": "Plants",
            "reply": "Ready",
            "key": "plant",
            "title": "Plants",
            "blocks": [],
            "definition": {
                "label": "Plant",
                "plural": "Plants",
                "title_field": "turn",
                "fields": [
                    {**field("member", "turn"), **noise},
                    field("record", "shop", type_key="nowhere"),
                    field("record", "parent", type_key="plant"),
                    {**field("number", "size"), "options": ["a"], "min": 1, "max": 9},
                    {**TITLE, **noise},
                ],
            },
        }
    )
    run_turn(owner, "Track our plants", "draft-noise-key")
    saved = Resource.objects.get(kind="type").body
    # A person cannot name a plant, so the first field with words of its own does.
    assert saved["title_field"] == "title"
    fields = {f["key"]: f for f in saved["fields"]}
    assert (fields["shop"]["kind"], fields["shop"]["type_key"]) == ("text", None)
    assert (fields["parent"]["kind"], fields["parent"]["type_key"]) == ("record", "plant")
    assert (fields["size"]["min"], fields["size"]["max"], fields["size"]["options"]) == (1, 9, [])
    assert fields["turn"]["kind"] == "member"


def test_a_page_draft_creates_linked_collections_in_a_working_order(owner, model):
    apply(owner, [collection("place")])
    model.return_value = json.dumps(
        {
            "summary": "Trips",
            "reply": "Ready",
            "page_key": "home",
            "title": "Home",
            "new_types": [
                {
                    "key": "trip",
                    "label": "Trip",
                    "plural": "Trips",
                    "fields": [
                        TITLE,
                        field("record", "guide", type_key="guide"),
                        field("record", "to", type_key="place"),
                    ],
                },
                {"key": "guide", "label": "Guide", "plural": "Guides", "fields": [TITLE]},
            ],
            "blocks": [],
        }
    )
    run_turn(owner, "Add trips and guides to the page", "linked-draft-key", current_page_key="home")
    fields = {f["key"]: f for f in Resource.objects.get(kind="type", key="trip").body["fields"]}
    assert (fields["guide"]["type_key"], fields["to"]["type_key"]) == ("guide", "place")


def test_names_are_put_back_into_what_an_outside_model_said(owner, shelf):
    text = f"{member_key(shelf)} has 3, member_999999 has none, and remember_{shelf.pk} is a word."
    assert say_names(owner, text).startswith("Robin has 3, member_999999 has none, and remember_")
