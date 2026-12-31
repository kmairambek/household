"""Changing, removing and bringing back configuration after a family has used it."""

from datetime import date

import pytest
from test_kernel import apply, make_type, member, record

from household.configuration import archived_items
from household.kernel import KernelError, describe, query_rows, undo
from household.models import Resource
from household.workflows import notifications, run_due
from household_sdk.contracts import Query, UndoRequest

TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}
KIND = {"key": "kind", "label": "Kind", "kind": "choice", "options": ["Red", "Blue"]}
DAY = {"key": "day", "label": "Day", "kind": "date"}


def fields(*changes):
    base = {f["key"]: f for f in (TITLE, KIND, DAY)}
    for change in changes:
        base[change["key"]] = {**base.get(change["key"], {}), **change}
    return list(base.values())


def refused(actor, ops, code):
    before = actor.household.__class__.objects.get(pk=actor.household_id).version
    with pytest.raises(KernelError) as error:
        apply(actor, ops)
    assert error.value.code == code
    assert actor.household.__class__.objects.get(pk=actor.household_id).version == before
    return error.value


def config(op, kind, key):
    return {"op": "config." + op, "kind": kind, "key": key}


@pytest.fixture
def used(owner):
    apply(owner, [make_type(fields=fields()), record(data={"title": "One", "kind": "Red"})])
    return owner


@pytest.mark.parametrize(
    "change,code",
    [
        ({"key": "kind", "options": ["Blue"]}, "option_in_use"),
        ({"key": "day", "kind": "text"}, "field_kind_fixed"),
        ({"key": "day", "required": True}, "field_required_fixed"),
        ({"key": "day", "read": "adults"}, "field_policy_fixed"),
        ({"key": "new", "label": "New", "kind": "text", "required": True}, "field_required_fixed"),
    ],
)
def test_changes_that_would_break_saved_values_are_refused(used, change, code):
    refused(used, [make_type(fields=fields(change))], code)


def test_removed_field_and_archived_use_of_an_option_are_refused(used):
    refused(used, [make_type(fields=[TITLE, KIND])], "field_removed")
    apply(used, [{"op": "records.archive", "key": "first"}])
    error = refused(used, [make_type(fields=fields({"key": "kind", "options": ["Blue"]}))], "option_in_use")
    assert error.params["options"] == "Red"


def test_safe_changes_keep_values_and_undo(used):
    changed = apply(
        used,
        [
            make_type(
                fields=[
                    {**DAY, "label": "Date", "hidden": True},
                    {**TITLE, "required": False},
                    {**KIND, "options": ["Green", "Red"]},
                ]
            )
        ],
    )
    body = Resource.objects.get(kind="type").body
    assert [f["key"] for f in body["fields"]] == ["day", "title", "kind"]
    assert query_rows(used, Query(type_key="note"))["rows"][0]["body"]["data"]["kind"] == "Red"
    undo(used, changed["id"], UndoRequest(expected_version=changed["version"], idempotency_key="undo-edit"))
    assert [f["key"] for f in Resource.objects.get(kind="type").body["fields"]] == ["title", "kind", "day"]


def test_option_check_reads_a_field_key_literally(owner):
    odd = {"key": "a__lt", "label": "Odd", "kind": "choice", "options": ["Red", "Blue"]}
    apply(owner, [make_type(fields=[TITLE, odd]), record(data={"title": "One", "a__lt": "Red"})])
    refused(owner, [make_type(fields=[TITLE, {**odd, "options": ["Blue"]}])], "option_in_use")
    apply(owner, [make_type(fields=[TITLE, {**odd, "options": ["Red"]}])])


PAGE = {
    "op": "ui.put_page",
    "key": "notes",
    "definition": {
        "title": "Notes page",
        "components": [{"key": "all", "kind": "table", "title": "All", "query_key": "q_notes"}],
    },
}
QUERY = {"op": "query.save", "key": "q_notes", "definition": {"type_key": "note"}}
REMINDER = {
    "op": "workflow.put",
    "key": "due",
    "definition": {"label": "Due", "type_key": "note", "date_field": "day", "recipients": "household"},
}


def test_removal_names_what_still_uses_it(used):
    apply(used, [QUERY, PAGE, REMINDER])
    error = refused(used, [config("archive", "type", "note")], "config_in_use")
    assert error.params == {"names": "Due", "hidden": 0}
    assert (
        refused(used, [config("archive", "query", "q_notes")], "config_in_use").params["names"]
        == "Notes page"
    )


def test_another_persons_private_page_blocks_without_being_named(used):
    other = member(used, "adult")
    secret = {
        "op": "ui.put_page",
        "key": "secret",
        "definition": {
            "title": "Surprise party",
            "policy": {"read": "private", "write": "private"},
            "components": [{"key": "all", "kind": "table", "title": "All", "type_key": "note"}],
        },
    }
    apply(other, [secret])
    error = refused(used, [config("archive", "type", "note")], "config_in_use")
    assert error.params["hidden"] == 1 and "Surprise" not in error.message + str(error.params)
    refused(used, [config("archive", "page", "secret")], "not_found")


def test_remove_everything_and_bring_it_back(used):
    apply(
        used,
        [QUERY, PAGE, REMINDER, record("dated", data={"title": "Dated", "day": date.today().isoformat()})],
    )
    assert run_due() == 1 and len(notifications(used)) == 1
    apply(
        used,
        [
            config("archive", k, key)
            for k, key in [("workflow", "due"), ("page", "notes"), ("query", "q_notes"), ("type", "note")]
        ],
    )
    assert describe(used)["resources"] == []
    # The worker, inbox and record routes stay quiet about what was removed.
    assert run_due() == 0 and notifications(used) == []
    refused(used, [{"op": "records.update", "key": "first", "data": {"title": "x"}}], "not_found")
    refused(used, [make_type(fields=fields())], "archived_key")
    refused(used, [config("restore", "page", "notes")], "config_needs_other")
    items = {item["label"]: item for item in archived_items(used)["items"]}
    assert items.keys() == {"Notes", "Notes page", "Due"}
    assert [n["key"] for n in items["Notes page"]["needs"]] == ["note", "q_notes"]
    apply(
        used,
        [
            config("restore", k, key)
            for k, key in [("type", "note"), ("query", "q_notes"), ("page", "notes"), ("workflow", "due")]
        ],
    )
    assert query_rows(used, Query(type_key="note"))["total"] == 2
    assert len(notifications(used)) == 1


def test_archive_list_and_restore_follow_permissions(used):
    child, viewer = member(used), member(used, "viewer")
    apply(used, [record("mine", visibility="private", data={"title": "Diary"})])
    apply(used, [{"op": "records.archive", "key": key} for key in ("first", "mine")])
    apply(used, [PAGE | {"definition": {"title": "Notes page"}}, config("archive", "page", "notes")])
    assert {i["label"] for i in archived_items(used)["items"]} == {"One", "Diary", "Notes page"}
    assert {i["label"] for i in archived_items(child)["items"]} == {"One"}
    assert archived_items(viewer)["items"] == []
    refused(child, [config("restore", "page", "notes")], "forbidden")
    refused(child, [{"op": "records.restore", "key": "mine"}], "forbidden")
    apply(child, [{"op": "records.restore", "key": "first"}])


def test_restored_entry_must_still_fit_its_collection(owner):
    added = apply(owner, [make_type(fields=[TITLE])])
    grown = apply(owner, [make_type(fields=[TITLE, KIND])])
    made = apply(owner, [record(data={"title": "One", "kind": "Red"})])
    assert added["version"] == 1
    for change in (made, grown):
        version = owner.household.__class__.objects.get(pk=owner.household_id).version
        undo(
            owner,
            change["id"],
            UndoRequest(expected_version=version, idempotency_key="undo-" + change["id"][:8]),
        )
    refused(owner, [{"op": "records.restore", "key": "first"}], "invalid_record")


def test_only_the_person_who_added_a_record_changes_who_sees_it(used):
    child, adult = member(used), member(used, "adult")
    apply(child, [record("wish", data={"title": "Wish"})])
    refused(
        adult,
        [{"op": "records.update", "key": "wish", "data": {}, "visibility": "private"}],
        "visibility_owner",
    )
    apply(child, [{"op": "records.update", "key": "wish", "data": {}, "visibility": "private"}])
    assert query_rows(adult, Query(type_key="note"))["total"] == 1
    # A child cannot move an entry out of their own sight.
    refused(child, [{"op": "records.update", "key": "wish", "data": {}, "visibility": "adults"}], "forbidden")
    apply(child, [{"op": "records.update", "key": "wish", "data": {}, "visibility": "household"}])
    assert query_rows(adult, Query(type_key="note"))["total"] == 2


def test_removed_page_key_can_start_again_with_another_audience(owner):
    home = {"op": "ui.put_page", "key": "home", "definition": {"title": "Home", "policy": {"read": "adults"}}}
    apply(owner, [home, config("archive", "page", "home")])
    home["definition"] = {"title": "Home", "policy": {"read": "household"}}
    apply(owner, [home])
    home["definition"] = {"title": "Home", "policy": {"read": "adults"}}
    refused(owner, [home], "immutable_policy")


def test_removed_connection_hides_its_links(owner):
    person = make_type(fields=[TITLE])
    person["key"] = "person"
    apply(
        owner,
        [
            make_type(fields=[TITLE]),
            person,
            {
                "op": "schema.put_relation",
                "key": "about",
                "label": "About",
                "from_type": "note",
                "to_type": "person",
            },
            record("one"),
            {**record("sam"), "type_key": "person"},
            {
                "op": "records.link",
                "key": "link",
                "relation_key": "about",
                "from_key": "one",
                "to_key": "sam",
            },
        ],
    )
    refused(owner, [config("archive", "type", "person")], "config_in_use")
    apply(owner, [config("archive", "relation", "about")])
    assert {r["kind"] for r in describe(owner)["resources"]} == {"type"}
    apply(owner, [config("restore", "relation", "about")])
    assert {"relation", "edge"} <= {r["kind"] for r in describe(owner)["resources"]}


def test_configuration_saved_before_these_options_still_works(used):
    apply(used, [QUERY, PAGE])
    for obj in Resource.objects.filter(kind__in=["type", "page"]):
        obj.body.pop("icon", None)
        for field in obj.body.get("fields", []):
            field.pop("hidden", None)
        obj.save()
    assert {r["key"] for r in describe(used)["resources"]} == {"note", "notes", "q_notes"}
    apply(used, [make_type(fields=fields({"key": "kind", "label": "Colour", "hidden": True}))])
    apply(used, [config("archive", "page", "notes"), config("restore", "page", "notes")])
