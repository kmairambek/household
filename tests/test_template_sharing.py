"""One household gives its setup to another: what is in the file, what never is, and what a file may do."""

import copy
import json
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from test_kernel import apply

from household import template_sharing
from household.kernel import KernelError, describe, undo
from household.models import ChangeSet, Member, Resource
from household.template_catalog import TemplateInput, apply_templates, template_files
from household.template_sharing import ExportInput, ImportInput, export_template, import_template
from household_sdk.contracts import UndoRequest
from household_sdk.templates import Part, Sample


def field(key, kind="text", **rest):
    return {"key": key, "label": key.title(), "kind": kind, **rest}


def collection(key, *fields, **rest):
    body = {"label": key.title(), "plural": key.title() + "s", "title_field": "title"}
    return {
        "op": "schema.put_type",
        "key": key,
        "definition": {**body, "fields": [field("title", required=True), *fields], **rest},
    }


def query(key, type_key, **rest):
    return {"op": "query.save", "key": key, "definition": {"type_key": type_key, **rest}}


def page(key, *blocks, **rest):
    return {
        "op": "ui.put_page",
        "key": key,
        "definition": {"title": key.title(), "components": [*blocks], **rest},
    }


def block(key, kind="table", **rest):
    return {"key": key, "kind": kind, "title": key.title(), **rest}


def save(actor, **chosen):
    return export_template(actor, ExportInput(label="Our setup", **chosen))


def bring(actor, file, **rest):
    actor.household.refresh_from_db()
    request = {
        "confirmed": True,
        "expected_version": actor.household.version,
        "idempotency_key": "bring-it-in",
    }
    return import_template(actor, ImportInput(file=json.loads(json.dumps(file)), **{**request, **rest}))


def live(actor, kind):
    return {
        r.key: r.body for r in Resource.objects.filter(household=actor.household, kind=kind, archived=False)
    }


@pytest.fixture
def garden(owner):
    """Pages, a link, a relation, a reminder and entries with things nobody wants to give away."""
    me = f"member_{owner.pk}"
    apply(
        owner,
        [
            collection("room", field("old", hidden=True)),
            collection(
                "plant",
                field("room", "record", type_key="room"),
                field("carer", "member"),
                field("state", "choice", options=["Fine", "Thirsty"]),
                field("watered", "date"),
                field("photo", "file", accept=["image"]),
                policy={"read": "adults", "write": "adults", "sealed": True},
            ),
            {
                "op": "schema.put_relation",
                "key": "near",
                "label": "Near",
                "from_type": "plant",
                "to_type": "room",
            },
            {"op": "records.create", "key": "attic", "type_key": "room", "data": {"title": "Secret attic"}},
            {
                "op": "records.create",
                "key": "fern",
                "type_key": "plant",
                "data": {"title": "Private fern", "room": "attic", "carer": me, "state": "Fine"},
            },
            query(
                "mine",
                "plant",
                where=[
                    {"field": "carer", "op": "eq", "value": me},
                    {"field": "room", "op": "eq", "value": "attic"},
                    {"field": "state", "op": "eq", "value": "Thirsty"},
                ],
            ),
            page(
                "garden",
                block("thirsty", "list", query_key="mine", fields=["state"]),
                block("note", "text", text="Rain water only"),
                policy={"read": "adults", "write": "adults"},
            ),
            {
                "op": "workflow.put",
                "key": "water",
                "definition": {
                    "label": "Water",
                    "type_key": "plant",
                    "date_field": "watered",
                    "schedule": "every",
                    "every": {"count": 3, "unit": "day"},
                },
            },
        ],
    )
    return owner


def test_a_setup_travels_without_entries_people_or_the_household(garden, another_home):
    saved = save(garden, page_keys=["garden"], workflow_keys=["water"])
    text = json.dumps(saved["file"], ensure_ascii=False)
    for private in ("fern", "attic", "member_", garden.household.name, str(garden.household.id), "Old"):
        assert private not in text, private
    # What the page needs came along, and the person is told about it and about the filters that were dropped.
    assert sorted(saved["added"]) == ["Plants", "Rooms"]
    assert saved["left_out"] == [
        {"where": "Thirsty", "what": "Carer"},
        {"where": "Thirsty", "what": "Room"},
    ]
    assert saved["filename"] == "our_setup.household.json"
    [shown] = saved["contents"]["pages"]
    assert shown["blocks"][0]["filters"] == [{"field": "State", "values": ["Thirsty"]}]
    assert shown["blocks"][1]["text"] == "Rain water only"

    preview = import_template(another_home, ImportInput(file=saved["file"]))
    assert preview["contents"] == saved["contents"] and preview["label"] == "Our setup"
    assert not Resource.objects.filter(household=another_home.household).exists()
    done = bring(another_home, saved["file"])
    assert len(done["changes"]) == 1 and done["page_keys"] == ["garden"]
    types = live(another_home, "type")
    assert types["plant"]["policy"] == {"read": "adults", "write": "adults", "sealed": True}
    assert [f["key"] for f in types["room"]["fields"]] == ["title"]
    assert live(another_home, "relation")["near"]["from_type"] == "plant"
    assert live(another_home, "workflow")["water"]["every"]["count"] == 3
    assert not live(another_home, "record")

    undo(
        another_home,
        done["changes"][0]["id"],
        UndoRequest(expected_version=done["version"], idempotency_key="not-for-us"),
    )
    assert not Resource.objects.filter(household=another_home.household, archived=False).exists()


def test_a_reminder_on_a_hidden_date_is_left_out_and_named(owner, another_home):
    every = {"count": 3, "unit": "day", "until_field": "end"}
    rule = {"label": "Water", "type_key": "plant", "date_field": "watered", "schedule": "every"}
    dates = field("watered", "date"), field("end", "date")
    apply(
        owner,
        [
            collection("plant", *dates),
            {"op": "workflow.put", "key": "water", "definition": {**rule, "every": every}},
            {
                "op": "workflow.put",
                "key": "always",
                "definition": {**rule, "every": {**every, "until_field": None}},
            },
        ],
    )
    apply(owner, [collection("plant", dates[0], field("end", "date", hidden=True))])
    saved = save(owner, workflow_keys=["water", "always"])
    assert saved["left_out"] == [{"where": "Water", "what": "End"}]
    assert len(saved["contents"]["reminders"]) == 1
    bring(another_home, saved["file"], confirmed=True)
    assert [body["every"]["until_field"] for body in live(another_home, "workflow").values()] == [None]


def test_a_file_never_touches_what_has_the_same_name(garden):
    saved = save(garden, page_keys=["garden"], workflow_keys=["water"])["file"]
    before = {(r.kind, r.key): r.body for r in Resource.objects.all()}
    done = bring(garden, saved, name="Balcony")
    assert before == {(r.kind, r.key): r.body for r in Resource.objects.filter(version__lt=done["version"])}
    assert done["page_keys"] == ["garden_2"] and set(done["type_keys"]) == {"room_2", "plant_2"}
    new = live(garden, "type")["plant_2"]
    assert new["plural"] == "Plants · Balcony"
    assert next(f for f in new["fields"] if f["key"] == "room")["type_key"] == "room_2"
    assert live(garden, "query")["mine_2"]["type_key"] == "plant_2"
    assert live(garden, "page")["garden_2"]["components"][0]["query_key"] == "mine_2"
    assert live(garden, "workflow")["water_2"]["type_key"] == "plant_2"
    # The same request again answers the same and adds nothing.
    count, version = ChangeSet.objects.count(), done["version"] - 1
    assert bring(garden, saved, name="Balcony", expected_version=version) == done
    assert ChangeSet.objects.count() == count
    with pytest.raises(KernelError) as error:
        bring(garden, saved, name="Terrace", expected_version=version)
    assert error.value.code == "idempotency_conflict"


def test_only_what_a_person_can_see_goes_into_their_file(garden):
    user = get_user_model().objects.create_user("other-adult")
    other = Member.objects.create(household=garden.household, user=user, role="adult")
    secret = collection("diary", policy={"read": "private", "write": "private"})
    apply(
        garden,
        [
            secret,
            query("days", "diary"),
            page("mixed", block("a", query_key="days"), block("b", "form", type_key="room")),
        ],
    )
    with pytest.raises(KernelError, match="not found"):
        save(other, type_keys=["diary"])
    saved = save(other, page_keys=["mixed"])
    assert "iary" not in json.dumps(saved)
    assert [b["key"] for b in saved["file"]["operations"][-1]["definition"]["components"]] == ["b"]


@pytest.mark.parametrize("role", ["member", "child", "viewer"])
def test_only_adults_give_or_bring_templates(garden, role):
    user = get_user_model().objects.create_user("no-adult")
    member = Member.objects.create(household=garden.household, user=user, role=role)
    file = save(garden, type_keys=["room"])["file"]
    for attempt in (lambda: save(member, type_keys=["room"]), lambda: bring(member, file)):
        with pytest.raises(KernelError) as error:
            attempt()
        assert error.value.code == "forbidden"


def test_collections_that_point_to_each_other_arrive_whole(owner, another_home):
    apply(
        owner,
        [collection("dog"), collection("vet", field("patient", "record", type_key="dog", required=True))],
    )
    dog = describe(owner)["resources"][0]["body"]
    dog["fields"] += [field("doctor", "record", type_key="vet"), field("mother", "record", type_key="dog")]
    apply(owner, [{"op": "schema.put_type", "key": "dog", "definition": dog}])
    bring(another_home, save(owner, type_keys=["dog"])["file"])
    links = {
        key: {f["key"]: f["type_key"] for f in body["fields"] if f["type_key"]}
        for key, body in live(another_home, "type").items()
    }
    assert links == {"dog": {"doctor": "vet", "mother": "dog"}, "vet": {"patient": "dog"}}


@pytest.mark.parametrize("key", sorted(template_files()))
def test_every_shipped_template_survives_being_given_on(owner, another_home, key):
    apply_templates(owner, TemplateInput(keys=[key], expected_version=0, idempotency_key="first-household"))
    here = {kind: live(owner, kind) for kind in ("type", "query", "page", "workflow", "relation")}
    chosen = {f"{kind}_keys": list(here[kind]) for kind in ("type", "page", "workflow")}
    saved = save(owner, **chosen)
    assert saved["left_out"] == [] and saved["added"] == []
    bring(another_home, saved["file"])
    assert here == {kind: live(another_home, kind) for kind in here}


def with_part(file, *operations):
    return {**file, "operations": [*file["operations"], *operations]}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda f: with_part(f, {"op": "ui.set_theme", "accent": "teal"}), "template_invalid"),
        (lambda f: with_part(f, {"op": "records.archive", "key": "attic"}), "template_invalid"),
        (
            lambda f: with_part(f, {"op": "config.archive", "kind": "type", "key": "plant"}),
            "template_invalid",
        ),
        # Mentions something of this household instead of something in the file.
        (lambda f: with_part(f, page("spy", block("a", type_key="plant"))), "template_invalid"),
        (
            lambda f: with_part(f, page("odd", block("a", type_key="room", fields=["gone"]))),
            "template_invalid",
        ),
        (lambda f: with_part(f, collection("$t:nowhere")), "template_invalid"),
        (lambda f: {**f, "samples": [{"op": "schema.put_type"}]}, None),
        (lambda f: {**f, "format": "household.template.v2"}, "template_newer"),
        (lambda f: {**f, "webhook": "https://example.com"}, "template_unreadable"),
        (lambda f: {"films": []}, "template_unreadable"),
        (lambda f: {**f, "operations": f["operations"] * 151}, "template_unreadable"),
    ],
)
def test_a_file_from_outside_can_only_add_what_belongs_to_it(garden, change, code):
    file = save(garden, type_keys=["room"])["file"]
    count = Resource.objects.count()
    for confirmed in (False, True):
        if code is None:
            bring(
                garden, change(copy.deepcopy(file)), confirmed=confirmed, idempotency_key="no-samples-asked"
            )
            continue
        with pytest.raises(KernelError) as error:
            bring(garden, change(copy.deepcopy(file)), confirmed=confirmed)
        assert error.value.code == code and error.value.status == 422
    assert Resource.objects.count() == count + (code is None)


def test_examples_come_only_when_asked_for(owner):
    file = template_files()["garage"].model_dump(mode="json", exclude_defaults=True)
    assert import_template(owner, ImportInput(file=file))["samples"] == len(file["samples"])
    bring(owner, file)
    assert not live(owner, "record")
    bring(owner, file, with_samples=True, idempotency_key="with-examples")
    rows = live(owner, "record").values()
    assert len(rows) == len(file["samples"])
    # An example points to the example beside it, under whatever key that one got.
    assert {v for r in rows for k, v in r["data"].items() if k == "vehicle"} <= live(owner, "record").keys()


def test_the_example_in_the_guide_works_in_a_language_it_does_not_have(owner):
    guide = (Path(__file__).parents[1] / "docs/templates.md").read_text()
    file = json.loads(guide.split("```json")[1].split("```")[0])
    bring(owner, file)
    assert live(owner, "type")["plant"]["plural"] == "Plants"
    request = ImportInput(file=file)
    for language, words in (("de", "Zimmerpflanzen"), ("ru", "House plants")):
        assert template_sharing.in_language(template_sharing.read_file(request.file).label, language) == words


def test_nothing_chosen_makes_no_file(owner):
    with pytest.raises(KernelError) as error:
        save(owner)
    assert error.value.code == "template_empty"


def test_every_mention_in_the_contract_is_renamed():
    """A new kind of reference has to be handled in template_build.relink before it can be shared."""
    from pydantic import TypeAdapter

    def mentions(value, name=""):
        if isinstance(value, dict):
            for key, child in value.get("properties", {}).items():
                if key.endswith("_key") or key.endswith("_type"):
                    yield key
                yield from mentions(child)
            for key, child in value.items():
                if key != "properties":
                    yield from mentions(child)
        elif isinstance(value, list):
            for child in value:
                yield from mentions(child)

    assert set(mentions(TypeAdapter(list[Part | Sample]).json_schema())) == {
        *("type_key", "query_key", "relation_key"),
        *("from_type", "to_type", "from_key", "to_key"),
    }


def test_a_change_can_be_as_large_as_a_whole_setup(owner):
    operations = [collection(f"list_{n}") for n in range(60)]
    execute_all = [*operations, *(page(f"page_{n}", block("a", type_key=f"list_{n}")) for n in range(60))]
    apply(owner, execute_all)
    saved = save(owner, page_keys=[f"page_{n}" for n in range(60)])
    assert len(saved["file"]["operations"]) == 120
