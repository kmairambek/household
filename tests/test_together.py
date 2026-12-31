"""Several people using one household at the same time."""

import importlib
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.apps import apps
from django.db import close_old_connections, connection, transaction
from pydantic import ValidationError
from test_kernel import apply, make_type, member, record

from household.agent import run_turn
from household.integration_models import Webhook, WebhookDelivery
from household.kernel import KernelError, describe, execute, query_rows, undo
from household.models import ChangeSet, Household, Member, NotificationDelivery, Resource, TelegramChat
from household_sdk.contracts import ChangeRequest, Query, UndoRequest

TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}
KIND = {"key": "kind", "label": "Kind", "kind": "choice", "options": ["Red", "Blue"]}
PRICE = {"key": "price", "label": "Price", "kind": "number"}
SECRET = {"key": "secret", "label": "Secret", "kind": "text", "read": "private"}


def version(actor):
    return Household.objects.get(pk=actor.household_id).version


def update(key="first", **data):
    return {"op": "records.update", "key": key, "data": data or {"title": "Changed"}}


def query(key="q_kinds", **definition):
    base = {"type_key": "note", "aggregate": "count", "group_by": {"field": "kind"}}
    return {"op": "query.save", "key": key, "definition": {**base, **definition}}


def block(key="all", kind="table", **more):
    body = {"key": key, "kind": kind, "title": key.title(), **more}
    if kind != "text" and "query_key" not in more:
        body.setdefault("type_key", "note")
    return body


CHART = block("chart", "chart", query_key="q_kinds", chart={"type": "bar"})


def page(*blocks, key="notes", **more):
    return {
        "op": "ui.put_page",
        "key": key,
        "definition": {"title": key.title(), "components": list(blocks), **more},
    }


def private_type(key="diary"):
    return {
        "op": "schema.put_type",
        "key": key,
        "definition": {
            "label": "Diary",
            "plural": "Diaries",
            "title_field": "title",
            "fields": [TITLE],
            "policy": {"read": "private", "write": "private"},
        },
    }


def arrange(*components, key="notes"):
    return {"op": "ui.arrange_page", "key": key, "components": list(components)}


def take_back(actor, receipt):
    request = UndoRequest(
        expected_version=version(actor), idempotency_key=f"undo-{actor.id}-" + receipt["id"]
    )
    return undo(actor, receipt["id"], request)


def refused(code, action, *args, **kwargs):
    count = ChangeSet.objects.count()
    with pytest.raises(KernelError) as error:
        action(*args, **kwargs)
    assert error.value.code == code
    assert ChangeSet.objects.count() == count
    return error.value


def blocks(key="notes"):
    return [c["key"] for c in Resource.objects.get(kind="page", key=key).body["components"]]


def of_kind(actor, kind):
    return [r for r in describe(actor)["resources"] if r["kind"] == kind]


@pytest.fixture
def home(owner):
    apply(owner, [make_type(fields=[TITLE, KIND, PRICE]), record(data={"title": "One", "kind": "Red"})])
    return SimpleNamespace(owner=owner, partner=member(owner, "adult"), child=member(owner))


# Conflicts


def test_only_a_change_to_the_same_item_is_a_conflict(home):
    read = version(home.owner)
    apply(home.partner, [record("second")])
    apply(home.partner, [make_type(fields=[TITLE, KIND, PRICE, {**PRICE, "key": "size"}])])
    apply(home.owner, [update(), record("third"), page(block())], version=read)
    error = refused("version_conflict", apply, home.partner, [record("fourth"), update()], version=read)
    assert error.params == {"names": "Changed"}
    assert not Resource.objects.filter(key="fourth").exists()
    # The same person cannot overwrite their own newer version from an old screen either.
    refused("version_conflict", apply, home.owner, [page(block())], version=read)


def test_one_request_may_write_an_item_twice(home):
    read = version(home.owner)
    apply(home.partner, [record("second")])
    apply(home.owner, [update(price=1), update(price=2)], version=read)
    assert Resource.objects.get(key="first").body["data"]["price"] == 2


def test_a_conflict_never_names_what_the_person_cannot_see(home):
    apply(
        home.partner,
        [
            private_type(),
            page(block(type_key="diary"), key="secret_plans", policy={"read": "private", "write": "private"}),
        ],
    )
    error = refused("version_conflict", apply, home.owner, [page(block(), key="secret_plans")], version=1)
    assert error.params == {"names": "", "context": "unnamed"}
    assert "ecret" not in error.message


def test_a_conflict_on_an_entry_made_private_does_not_show_its_title(home):
    apply(home.partner, [record("gift", data={"title": "Lamp"})])
    read = version(home.owner)
    hide = {**update("gift", title="A surprise trip"), "visibility": "private"}
    apply(home.partner, [hide])
    error = refused("version_conflict", apply, home.owner, [update("gift")], version=read)
    assert error.params == {"names": "", "context": "unnamed"}
    assert "surprise" not in error.message
    assert "surprise" not in refused("forbidden", apply, home.owner, [update("gift")]).message


def test_removed_while_someone_edits_is_a_named_conflict(home):
    read = version(home.owner)
    apply(home.partner, [{"op": "records.archive", "key": "first"}])
    assert refused("version_conflict", apply, home.owner, [update()], version=read).params["names"] == "One"


def test_a_version_from_another_history_is_refused(home):
    refused("version_unknown", apply, home.owner, [record("second")], version=99)
    done = apply(home.owner, [record("second")])
    request = UndoRequest(expected_version=99, idempotency_key="undo-from-future")
    refused("version_unknown", undo, home.owner, done["id"], request)


@pytest.mark.parametrize("same,saved", [(False, True), (True, False)])
def test_the_assistant_only_loses_its_change_to_a_real_conflict(home, settings, same, saved):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-local"
    apply(home.owner, [page(block())])
    draft = {
        "page_key": "notes",
        "title": "Our notes",
        "summary": "Rename",
        "reply": "Renamed.",
        "blocks": [{"key": "all", "title": "All", "kind": "table", "type_key": "note"}],
    }

    def slow_model(*args, **kwargs):
        # Someone saves while the model is still thinking.
        apply(home.partner, [page(block(), block("tips", "text", text="Hi"))] if same else [record("late")])
        return json.dumps(draft)

    with patch("household.agent.call_model", side_effect=slow_model):
        try:
            run_turn(home.owner, "Rename this page", "slow-turn-key", current_page_key="notes")
            error = None
        except KernelError as failure:
            error = failure
    title = Resource.objects.get(kind="page", key="notes").body["title"]
    assert (error is None, title == "Our notes") == (saved, saved)
    if not saved:
        assert error.code == "version_conflict" and error.params["names"] == "Notes"


@pytest.mark.django_db(transaction=True)
def test_postgres_different_items_saved_at_once_all_succeed(owner):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    apply(owner, [make_type(), *[record(f"n{i}") for i in range(6)]])

    def writer(index):
        close_old_connections()
        try:
            return apply(Member.objects.get(pk=owner.id), [update(f"n{index % 6}")], version=1)["version"]
        except KernelError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(writer, range(7)))
    # Six different entries are saved; the seventh writer wanted one that had just changed.
    assert sorted(map(str, results)) == ["2", "3", "4", "5", "6", "7", "version_conflict"]


# Nothing stops working


def test_people_changing_two_halves_cannot_break_a_page(home):
    apply(home.owner, [query()])
    read = version(home.owner)
    apply(home.owner, [page(CHART)])
    error = refused("would_break", apply, home.partner, [query(group_by=None)], version=read)
    assert error.params == {"names": "Notes"}
    # Changing both together is fine.
    apply(home.partner, [query(group_by=None), page(block("chart", "metric", query_key="q_kinds"))])


def test_a_choice_a_page_filters_by_cannot_disappear(home):
    apply(home.owner, [query(where=[{"field": "kind", "op": "eq", "value": "Blue"}]), page(CHART)])
    without_blue = make_type(fields=[TITLE, {**KIND, "options": ["Red"]}, PRICE])
    assert refused("would_break", apply, home.partner, [without_blue]).params["names"] == "Notes"


def test_somebody_elses_hidden_page_blocks_without_being_named(home):
    mine = {"read": "private", "write": "private"}
    apply(home.partner, [query(), page(CHART, key="secret_plans", policy=mine)])
    error = refused("would_break", apply, home.owner, [query(group_by=None)])
    assert error.params == {"names": "", "context": "unnamed"}


# Undo


def test_undo_my_change_after_unrelated_ones(home):
    mine = apply(home.owner, [update(title="Mine"), record("second")])
    apply(home.partner, [record("third"), make_type(fields=[TITLE, KIND, PRICE, SECRET])])
    apply(home.child, [update("third", title="Child")])
    done = take_back(home.owner, mine)
    assert Resource.objects.get(key="first").body["data"]["title"] == "One"
    assert Resource.objects.get(key="second").archived and not Resource.objects.get(key="third").archived
    take_back(home.owner, done)
    assert Resource.objects.get(key="first").body["data"]["title"] == "Mine"


def test_undo_names_what_changed_later(home):
    mine = apply(home.owner, [update(title="Mine"), record("second")])
    apply(home.partner, [update(title="Theirs")])
    assert refused("undo_conflict", take_back, home.owner, mine).params["names"] == "Theirs"
    assert not Resource.objects.get(key="second").archived


def test_undo_never_hides_what_others_added(owner):
    partner = member(owner, "adult")
    made = apply(owner, [make_type(fields=[TITLE, KIND])])
    entry = apply(partner, [record()])
    error = refused("undo_entries", take_back, owner, made)
    assert error.params == {"collection": "Notes", "count": 1}
    take_back(partner, entry)
    shared = apply(partner, [page(block())])
    assert refused("would_break", take_back, owner, made).params["names"] == "Notes"
    take_back(partner, shared)
    take_back(owner, made)
    assert not Resource.objects.filter(archived=False).exists()


def test_undo_keeps_a_field_others_have_filled(home):
    added = apply(
        home.owner, [make_type(fields=[TITLE, KIND, PRICE, {**PRICE, "key": "size", "label": "Size"}])]
    )
    filled = apply(home.partner, [update(size=4)])
    assert refused("undo_field", take_back, home.owner, added).params == {"field": "Size"}
    take_back(home.partner, filled)
    shown = apply(home.partner, [page(block(fields=["title", "size"]))])
    assert refused("would_break", take_back, home.owner, added).params["names"] == "Notes"
    take_back(home.partner, shown)
    take_back(home.owner, added)
    assert [f["key"] for f in Resource.objects.get(kind="type").body["fields"]] == ["title", "kind", "price"]


def test_undo_checks_options_and_required_values_against_later_entries(home):
    green = apply(
        home.owner, [make_type(fields=[TITLE, {**KIND, "options": ["Red", "Blue", "Green"]}, PRICE])]
    )
    apply(home.partner, [record("leaf", data={"title": "Leaf", "kind": "Green"})])
    assert refused("option_in_use", take_back, home.owner, green).params["options"] == "Green"
    optional = apply(
        home.owner,
        [
            make_type(
                fields=[{**TITLE, "required": False}, {**KIND, "options": ["Red", "Blue", "Green"]}, PRICE]
            )
        ],
    )
    apply(home.partner, [record("blank", data={"kind": "Red"})])
    refused("field_required_fixed", take_back, home.owner, optional)


def test_undoing_a_removal_brings_everything_back_and_can_be_repeated(home):
    apply(home.owner, [page(block())])
    gone = apply(
        home.owner,
        [
            {"op": "config.archive", "kind": "page", "key": "notes"},
            {"op": "config.archive", "kind": "type", "key": "note"},
        ],
    )
    back = take_back(home.owner, gone)
    assert query_rows(home.owner, Query(type_key="note"))["total"] == 1
    # The entry was there before the collection came back, so removing it again hides nothing new.
    take_back(home.owner, back)
    assert of_kind(home.owner, "type") == []


# A person's own view


def test_a_view_belongs_to_one_person_and_leaves_the_page_alone(home):
    viewer = member(home.owner, "viewer")
    apply(home.owner, [page(block(), block("tips", "text", text="Hi"))])
    before = Resource.objects.get(kind="page").body
    only_red = {"key": "all", "where": [{"field": "kind", "op": "eq", "value": "Red"}]}
    for person in (home.child, viewer):
        apply(person, [arrange({"key": "tips", "hidden": True}, only_red)])
        (view,) = of_kind(person, "view")
        assert view["body"]["page_key"] == "notes"
        assert [c["key"] for c in view["body"]["components"]] == ["tips", "all"]
    assert Resource.objects.get(kind="page").body == before
    assert of_kind(home.owner, "view") == []
    assert len(of_kind(home.child, "page")[0]["body"]["components"]) == 2


def test_someone_who_may_only_look_gains_nothing_else(home):
    viewer = member(home.owner, "viewer")
    apply(home.owner, [page(block())])
    hide = arrange({"key": "all", "hidden": True})
    refused("forbidden", apply, viewer, [hide, record("sneaky")])
    refused("forbidden", apply, viewer, [page()])
    made = apply(viewer, [hide])
    take_back(viewer, made)
    assert of_kind(viewer, "view") == []
    assert refused("not_found", take_back, home.owner, made)


def test_an_empty_arrangement_returns_to_the_shared_page(home):
    apply(home.owner, [page(block())])
    apply(home.child, [arrange({"key": "all", "hidden": True})])
    apply(home.child, [arrange()])
    assert of_kind(home.child, "view") == []
    apply(home.child, [arrange({"key": "all"})])
    assert len(of_kind(home.child, "view")) == 1


def test_a_view_cannot_reach_beyond_the_page_or_the_person(home):
    adults = {"read": "adults", "write": "adults"}
    apply(
        home.owner,
        [
            make_type(
                fields=[TITLE, KIND, PRICE, {**PRICE, "key": "cost", "label": "Cost", "read": "adults"}]
            ),
            query(where=[{"field": "price", "op": "gt", "value": n} for n in range(6)]),
            page(block(), CHART, block("tips", "text", text="Hi")),
            page(block(), key="adults_only", policy=adults),
        ],
    )
    cheap = [{"field": "cost", "op": "lt", "value": 5}]
    refused("not_found", apply, home.child, [arrange({"key": "all"}, key="adults_only")])
    refused("not_found", apply, home.child, [arrange({"key": "all"}, key="missing")])
    refused("unknown_block", apply, home.child, [arrange({"key": "missing"})])
    refused("invalid_query", apply, home.child, [arrange({"key": "all", "where": cheap})])
    refused("invalid_page", apply, home.child, [arrange({"key": "tips", "where": cheap})])
    many = [{"field": "price", "op": "lt", "value": n} for n in range(3)]
    refused("filter_limit", apply, home.child, [arrange({"key": "chart", "where": many})])
    apply(home.child, [arrange({"key": "chart", "where": many[:2]})])
    with pytest.raises(ValidationError):
        apply(home.child, [arrange({"key": "all"}, {"key": "all"})])


def test_nobody_is_told_about_a_personal_view(home, settings):
    settings.TELEGRAM_MODE = "mock"
    settings.WEBHOOK_ALLOWED_URLS = ["https://receiver.example/events"]
    TelegramChat.objects.create(
        household=home.owner.household, bound_by=home.owner, chat_id=-101, kind="group", post_activity=True
    )
    Webhook.objects.create(
        household=home.owner.household,
        created_by=home.owner,
        label="Receiver",
        url=settings.WEBHOOK_ALLOWED_URLS[0],
        events=["changes.committed"],
    )
    apply(home.owner, [page(block())])
    assert (NotificationDelivery.objects.count(), WebhookDelivery.objects.count()) == (1, 1)
    hidden = apply(home.child, [arrange({"key": "all", "hidden": True})])
    take_back(home.child, hidden)
    assert (NotificationDelivery.objects.count(), WebhookDelivery.objects.count()) == (1, 1)


def test_the_model_never_receives_personal_views(home, settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-local"
    apply(home.owner, [page(block())])
    apply(home.owner, [arrange({"key": "all", "where": [{"field": "title", "op": "eq", "value": "Marker"}]})])
    answer = json.dumps({"summary": "Dark", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]})
    with patch("household.agent.call_model", return_value=answer) as provider:
        run_turn(home.owner, "Use dark mode", "view-privacy-key")
    sent = str(provider.call_args_list)
    assert "Notes" in sent and "Marker" not in sent and "ui.arrange_page" not in sent


# Never erase what you cannot see


@pytest.fixture
def mixed(home):
    """The partner's page: a private block between two shared ones."""
    apply(home.partner, [private_type()])
    apply(
        home.partner, [page(block("top"), block("mine", type_key="diary"), block("end", "text", text="Hi"))]
    )
    return home


def test_unseen_blocks_keep_their_place(mixed):
    assert [c["key"] for c in of_kind(mixed.owner, "page")[0]["body"]["components"]] == ["top", "end"]
    apply(
        mixed.owner, [page(block("new", "text", text="New"), block("end", "text", text="Hi"), block("top"))]
    )
    assert blocks() == ["new", "end", "top", "mine"]
    apply(mixed.owner, [page()])
    assert blocks() == ["mine"]
    # Its author still decides.
    apply(mixed.partner, [page(block("top"))])
    assert blocks() == ["top"]


def test_a_new_block_cannot_replace_an_unseen_one(mixed):
    apply(mixed.owner, [page(block("top"), block("mine", "text", text="Same key"))])
    assert blocks() == ["top", "mine", "mine_2"]
    kept, new = Resource.objects.get(kind="page").body["components"][1:]
    assert kept["type_key"] == "diary" and new["text"] == "Same key"


def test_unseen_blocks_count_towards_the_limit(mixed):
    full = [block(f"b{i}", "text", text="x") for i in range(20)]
    refused("unseen_limit", apply, mixed.owner, [page(*full)])
    apply(mixed.owner, [page(*full[:19])])


def test_a_strip_shared_with_an_unseen_block_survives(home):
    apply(home.partner, [private_type()])
    strip = [block("left", rail="strip"), block("right", type_key="diary", rail="strip")]
    apply(home.partner, [page(*strip)])
    (seen,) = of_kind(home.owner, "page")[0]["body"]["components"]
    assert seen["rail"] is None
    apply(home.owner, [page({**seen, "title": "Renamed"})])
    left, right = Resource.objects.get(kind="page").body["components"]
    assert (left["title"], left["rail"], right["rail"]) == ("Renamed", "strip", "strip")
    apply(home.owner, [page()])
    assert Resource.objects.get(kind="page").body["components"][0]["rail"] is None


def test_unseen_fields_of_a_block_and_a_collection_stay(home):
    apply(home.partner, [private_type("plan")])
    own = private_type("plan")["definition"]
    # A shared collection whose author keeps one field private.
    shared = {**own, "fields": [TITLE, SECRET, PRICE], "policy": {"read": "household", "write": "adults"}}
    apply(home.partner, [{"op": "schema.put_type", "key": "trip", "definition": shared}])
    trips = block(type_key="trip", fields=["title", "secret", "price"])
    apply(home.partner, [page(trips)])
    seen = of_kind(home.owner, "page")[0]["body"]["components"][0]
    assert seen["fields"] == ["title", "price"]
    apply(home.owner, [page({**seen, "title": "Trips"})])
    assert Resource.objects.get(kind="page").body["components"][0]["fields"] == ["title", "secret", "price"]
    apply(home.owner, [page({**seen, "fields": ["price"]})])
    assert Resource.objects.get(kind="page").body["components"][0]["fields"] == ["secret", "price"]

    trip = next(r["body"] for r in of_kind(home.owner, "type") if r["key"] == "trip")
    assert [f["key"] for f in trip["fields"]] == ["title", "price"]
    renamed = {**trip, "plural": "Journeys"}
    apply(home.owner, [{"op": "schema.put_type", "key": "trip", "definition": renamed}])
    saved = Resource.objects.get(kind="type", key="trip").body
    assert saved["plural"] == "Journeys" and [f["key"] for f in saved["fields"]] == [
        "title",
        "secret",
        "price",
    ]
    clash = {**trip, "fields": [*trip["fields"], {**SECRET, "read": "household"}]}
    refused(
        "already_exists", apply, home.owner, [{"op": "schema.put_type", "key": "trip", "definition": clash}]
    )


def test_a_saved_query_somebody_cannot_see_is_not_replaced(home):
    apply(home.partner, [private_type(), query("q_diary", type_key="diary", group_by=None)])
    refused("already_exists", apply, home.owner, [query("q_diary")])
    assert Resource.objects.get(kind="query").body["type_key"] == "diary"


# Upgrade


def test_upgrade_starts_every_item_at_its_households_version(home, another_home):
    apply(another_home, [make_type()])
    Resource.objects.update(version=0)
    migration = importlib.import_module("household.migrations.0015_resource_version")
    with transaction.atomic():
        migration.start_at_household_version(apps, SimpleNamespace(connection=connection))
    read = version(home.owner)
    apply(home.partner, [update()])
    request = {
        "expected_version": read,
        "idempotency_key": "before-upgrade",
        "summary": "Old",
        "operations": [update()],
    }
    refused("version_conflict", execute, home.owner, ChangeRequest.model_validate(request))
    assert Resource.objects.get(household=another_home.household).version == 1
