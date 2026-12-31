"""One draft for a new space: a collection with any field, its page and its reminders, in one change."""

import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from test_kernel import apply, make_type

from household.agent import run_turn
from household.kernel import describe, query_rows, undo
from household.models import ChangeSet, Resource
from household.page_drafts import DraftBlock, DraftField
from household.planning import intent_for, reminded, rhythm
from household.space_drafts import KINDS, SpaceDraft, space_schema
from household.telegram_messages import message
from household_sdk.contracts import FieldDef, Query, UndoRequest

EMPTY = {"resources": []}


@pytest.fixture(autouse=True)
def local_model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"


def field(key, kind, **more):
    return {"key": key, "label": key.title(), "kind": kind, **more}


def space(fields=(), **changes):
    return {
        "summary": "Started a log",
        "reply": "Done.",
        "key": "service",
        "definition": {
            "label": "Service",
            "plural": "Services",
            "title_field": "name",
            "fields": [field("name", "text", required=True), *fields],
        },
        "title": "Services",
        **changes,
    }


def create(owner, draft, request="Create a list of services", key="space-turn-key"):
    with patch("household.agent.call_model", return_value=json.dumps(draft)) as model:
        return run_turn(owner, request, key), model


def saved(kind):
    return {r.key: r.body for r in Resource.objects.filter(kind=kind, archived=False)}


def test_every_kind_of_field_fits_in_a_new_space(owner):
    kinds = FieldDef.model_fields["kind"].annotation.__args__
    more = {"choice": {"options": ["Small", "Large"]}, "record": {"type_key": "note"}}
    apply(owner, [make_type()])
    create(owner, space([field(f"{kind}_value", kind, **more.get(kind, {})) for kind in kinds]))
    fields = {f["key"]: f["kind"] for f in saved("type")["service"]["fields"]}
    assert {fields[f"{kind}_value"] for kind in kinds} == set(kinds)


def test_every_kind_of_block_works_on_the_new_page_at_once(owner):
    fields = [field("cost", "money"), field("day", "date"), field("photo", "file"), field("done", "boolean")]
    more = {"chart": {"group_by": "day", "bucket": "month", "chart_type": "bar"}, "text": {"text": "Note"}}
    blocks = [{"kind": kind, "title": kind.title(), **more.get(kind, {})} for kind in KINDS]
    for part in (blocks[:8], blocks[8:]):
        SpaceDraft.model_validate(space(fields, blocks=part))
    result, _ = create(owner, space(fields, blocks=blocks[:8]))
    page = saved("page")["service"]["components"]
    assert [c["kind"] for c in page] == list(KINDS[:8]) and result["change"]
    assert all(c["type_key"] == "service" for c in page if c["kind"] != "text")
    for query in saved("query").values():
        query_rows(owner, Query.model_validate(query))
    # Plain blocks show the whole collection, so nothing extra is saved for them.
    assert {c["kind"] for c in page if c["query_key"]} == {"metric", "chart", "list"}


def test_a_block_the_collection_cannot_fill_is_named_and_the_rest_is_made(owner):
    blocks = [{"kind": "agenda", "title": "Calendar"}, {"kind": "table", "title": "All", "fields": ["ghost"]}]
    result, _ = create(owner, space(blocks=blocks))
    assert message("blocks_left_out", locale="en", names="Calendar") in result["message"]
    page = saved("page")["service"]["components"]
    assert [c["kind"] for c in page] == ["table", "form"] and page[0]["fields"] == []


def test_a_collection_and_its_reminder_are_one_change_and_one_undo(owner):
    reminder = {"label": "Service due", "schedule": "repeats", "unit": "year", "recipients": "household"}
    result, model = create(
        owner,
        space([field("day", "date")], reminders=[{**reminder, "date_field": "day"}]),
        "Track our car services and remind us every year",
    )
    assert "reminders" in model.call_args.args[1]["schema"]["properties"]
    rule = saved("workflow")["reminder"]
    assert (rule["type_key"], rule["date_field"], rule["every"]["unit"]) == ("service", "day", "year")
    assert ChangeSet.objects.count() == 1
    owner.household.refresh_from_db()
    undo(
        owner,
        result["change"]["id"],
        UndoRequest(expected_version=owner.household.version, idempotency_key="undo-space-key"),
    )
    assert not describe(owner)["resources"]


def test_a_reminder_without_a_date_gets_its_own_field(owner):
    reminder = {"label": "Water", "schedule": "repeats", "count": 3, "new_date_field": "Last watered"}
    create(owner, space(reminders=[reminder]), "Track our plants and remind me every 3 days")
    fields = {f["label"]: f["key"] for f in saved("type")["service"]["fields"]}
    assert saved("workflow")["reminder"]["date_field"] == fields["Last watered"]


def test_a_reminder_is_offered_only_to_a_message_about_one(owner):
    _, model = create(owner, space())
    schema = model.call_args.args[1]["schema"]
    assert "reminders" not in schema["properties"] and "SpaceReminder" not in schema["$defs"]


def test_a_request_for_a_new_place_and_a_reminder_works_next_to_other_collections(owner):
    """The message starts like a reminder, and nothing saved here is about it."""
    apply(owner, [make_type()])
    reminder = {"label": "Jab", "schedule": "once_before_a_date", "date_field": "day", "days_early": 7}
    none = {"summary": "Jabs", "reply": "", "type_key": None, "label": "Jab", "schedule": "repeats"}
    answers = [none, space([field("day", "date")], reminders=[reminder])]
    with patch("household.agent.call_model", side_effect=[json.dumps(a) for a in answers]):
        result = run_turn(owner, "Create a log of jabs and remind us a week before", "jabs-turn-key")
    assert result["change"] and saved("workflow")["reminder"]["days_before"] == 7


def test_the_model_sees_fields_and_blocks_but_nothing_the_compiler_settles():
    schema = space_schema()
    block = schema["$defs"]["DraftBlock"]["properties"]
    assert block["kind"]["enum"] == list(KINDS) and not {"type_key", "filters", "rail"} & block.keys()
    kinds = schema["$defs"]["DraftField"]["properties"]["kind"]["enum"]
    assert set(kinds) == set(DraftField.model_fields["kind"].annotation.__args__)


def test_a_goal_of_zero_means_no_goal():
    draft = space([field("cost", "money")])
    draft["blocks"] = [{"kind": "metric", "title": "Total", "target": "0", "chart_type": "progress"}]
    plan = SpaceDraft.model_validate(draft).to_plan(EMPTY, {})
    page = next(op for op in plan["operations"] if op["op"] == "ui.put_page")["definition"]
    assert [c["kind"] for c in page["components"]] == ["table", "metric", "form"]
    assert DraftBlock.model_validate(draft["blocks"][0]).target == "0"


def test_the_length_of_the_hold_is_short():
    from household.questions import HOLD

    assert HOLD == timedelta(minutes=10)


@pytest.mark.parametrize(
    ("text", "locale", "intent"),
    [
        ("Create a list of library books and remind me two days before", "en", "create_space"),
        ("Create a reminder for the shopping list", "en", "remind"),
        ("Track what the car costs and show a chart by month", "en", "create_space"),
        ("Track our spending on the homepage", "en", "build"),
        ("Create a homepage list of films", "en", "build"),
        ("Создай список растений и напоминай мне каждые 3 дня", "ru", "create_space"),
        ("Создай напоминание про список покупок", "ru", "remind"),
        ("Создай на главной список фильмов", "ru", "build"),
    ],
)
def test_what_a_command_names_first_is_what_it_makes(text, locale, intent):
    assert intent_for(text, {"resources": [{"kind": "type"}]}, locale) == intent


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("Track vaccines and remind us a week before", "household"),
        ("Please remind me about the bins", "self"),
        ("Напоминай всем каждый год", "household"),
        ("Напомни мне про фильтр", "self"),
        ("Set up a weekly reminder for the bins", None),
        ("Remind the users", None),
    ],
)
def test_who_a_reminder_is_for_is_read_from_the_words(text, who):
    assert reminded(text) == who


def test_the_words_of_the_person_decide_who_is_reminded(owner):
    reminder = {"label": "Service", "schedule": "repeats", "unit": "year", "recipients": "self"}
    create(owner, space(reminders=[reminder]), "Track car services and remind us every year")
    assert saved("workflow")["reminder"]["recipients"] == "household"


def test_entries_without_a_name_get_one(owner):
    draft = space()
    draft["definition"].update(title_field="day", fields=[field("day", "date"), field("cost", "money")])
    create(owner, draft)
    definition = saved("type")["service"]
    assert definition["title_field"] == "name"
    assert [f["key"] for f in definition["fields"]] == ["name", "day", "cost"]


def test_the_app_and_not_the_model_says_what_was_made(owner):
    invented = "You have spent 12,500 this month."
    result, model = create(owner, space([field("cost", "money")], reply=invented))
    assert "reply" not in model.call_args.args[1]["schema"]["properties"]
    assert invented not in result["message"]
    assert result["message"].startswith(
        message("space_ready", locale="en", title="Services", fields="Name, Cost")
    )


@pytest.mark.parametrize(
    ("text", "often"),
    [
        ("Remind me every three months", (3, "month")),
        ("Remind us every other week", (2, "week")),
        ("Remind me once a year", (1, "year")),
        ("Remind me every 10 days", (10, "day")),
        ("Напоминай каждые три месяца", (3, "month")),
        ("Напоминай нам каждую неделю", (1, "week")),
        ("Напоминай раз в 2 года", (2, "year")),
        ("Remind me every Monday", None),
        ("Remind me two days before", None),
        ("Remind me about everyday things each time", None),
    ],
)
def test_how_often_is_read_from_the_words(text, often):
    assert rhythm(text) == often


@pytest.mark.parametrize(
    ("schedule", "expected"),
    [
        ("repeats", ("every", 3)),
        ("once_before_a_date", ("every", 3)),
        ("birthday_or_anniversary", ("yearly", None)),
    ],
)
def test_the_words_of_the_person_decide_how_often(owner, schedule, expected):
    reminder = {"label": "Filter", "schedule": schedule, "unit": "month", "count": 1, "date_field": "changed"}
    draft = space([field("changed", "date")], reminders=[reminder])
    create(owner, draft, "Create a list of filters and remind me every three months")
    rule = saved("workflow")["reminder"]
    assert (rule["schedule"], (rule.get("every") or {}).get("count")) == expected


def test_a_title_field_that_does_not_exist_becomes_one_that_does(owner):
    draft = space()
    draft["definition"].update(title_field="id", fields=[field("day", "date"), field("what", "text")])
    create(owner, draft)
    assert saved("type")["service"]["title_field"] == "what"


@pytest.mark.parametrize("beside", [True, False])
def test_a_total_beside_a_chart_stays_one_number(owner, beside):
    grouped = {"aggregate": "sum", "aggregate_field": "cost", "group_by": "day", "bucket": "month"}
    chart = {"title": "By month", "kind": "chart", "chart_type": "bar", **grouped}
    blocks = [{"title": "Total", "kind": "metric", **grouped}, *([chart] if beside else [])]
    create(owner, space([field("day", "date"), field("cost", "money")], blocks=blocks))
    kinds = [part["kind"] for page in saved("page").values() for part in page["components"]]
    # Alone, a total by month is a chart. Next to one it is the total of what the chart shows.
    assert ("metric" in kinds) is beside and "chart" in kinds


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("Create a list of bikes and remind us every six months", 0),
        ("Create a list of bikes and remind us every six months, a week before", 7),
        ("Create a list of bikes and remind us in advance every six months", 7),
    ],
)
def test_nobody_is_reminded_early_without_asking_for_it(owner, text, days):
    reminder = {"label": "Service", "schedule": "repeats", "unit": "month", "count": 6, "date_field": "day"}
    draft = space([field("day", "date")], reminders=[{**reminder, "days_early": 7}])
    create(owner, draft, text)
    assert saved("workflow")["reminder"]["days_before"] == days


def test_a_label_that_only_repeats_the_request_becomes_the_name_of_the_space(owner):
    reminder = {"label": "Remind us every six months", "schedule": "repeats", "unit": "month", "count": 6}
    draft = space([field("day", "date")], reminders=[reminder], limitation="Amounts must be positive")
    result, _ = create(owner, draft, "Create a list of services and remind us every six months")
    assert saved("workflow")["reminder"]["label"] == "Services"
    # The model's remarks about limits are as unreliable as its replies.
    assert "positive" not in result["message"] and "Reminder: Services." in result["message"]
