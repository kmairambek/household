"""Asking the assistant for a reminder: which requests count, and what becomes of its answer."""

import json
from unittest.mock import patch

import pytest
from test_kernel import apply, record

from household.agent import run_turn
from household.kernel import describe
from household.models import ChangeSet, Resource
from household.planning import intent_for
from household.reminder_drafts import ReminderDraft, reminder_schema

TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}
USED, EMPTY = {"resources": [{"kind": "type"}]}, {"resources": []}


@pytest.fixture(autouse=True)
def local_model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"


@pytest.mark.parametrize(
    ("text", "locale", "intent"),
    [
        ("Remind me every 3 days to water the plants", "en", "remind"),
        ("Please remind us about bills three days before they are due", "en", "remind"),
        ("Set up a weekly reminder for the bins", "en", "remind"),
        ("Change the reminder for the plants to every 5 days", "en", "remind"),
        ("Remind me what we paid for the car", "en", "read"),
        ("What reminders do we have?", "en", "read"),
        ("Add milk to the list", "en", "add"),
        ("Напоминай мне каждые три дня полить цветы", "ru", "remind"),
        ("Напомни, сколько стоила машина", "ru", "read"),
    ],
)
def test_which_requests_are_about_a_reminder(text, locale, intent):
    assert intent_for(text, USED, locale) == intent
    if intent == "remind":
        assert intent_for(text, EMPTY, locale) == "create_space"


def plants(*fields, hidden=()):
    definition = {
        "label": "Plant",
        "plural": "Plants",
        "title_field": "title",
        "fields": [TITLE, *fields, *({**f, "hidden": True} for f in hidden)],
    }
    return {"op": "schema.put_type", "key": "note", "definition": definition}


WATERED = {"key": "watered", "label": "Watered", "kind": "date"}


def draft(**values):
    return {
        "summary": "Water the plants",
        "reply": "I will remind you every 3 days.",
        "type_key": "note",
        "label": "Water",
        "schedule": "repeats",
        "count": 3,
        "unit": "day",
        **values,
    }


def ask(actor, *answers, text="Remind me every 3 days to water the plants"):
    with patch("household.agent.call_model", side_effect=[json.dumps(a) for a in answers]) as model:
        return run_turn(actor, text, "reminder-turn"), model


def rule():
    return Resource.objects.get(kind="workflow").body


def test_a_reminder_uses_the_date_that_is_already_there(owner):
    apply(owner, [plants(WATERED), record()])
    values = draft(date_field="watered", time="20:00", days_early=9)
    result, model = ask(owner, values, text="Remind me early, every 3 days, to water the plants")
    assert model.call_count == 1 and result["change"]
    body = rule()
    assert body["schedule"] == "every" and body["date_field"] == "watered"
    assert (body["every"]["count"], body["every"]["unit"], body["every"]["time"]) == (3, "day", "20:00")
    # Notice as long as the pause itself is cut down instead of refused.
    assert body["days_before"] == 2 and body["recipients"] == "self"


def test_a_missing_date_is_added_and_the_person_is_told_to_fill_it_in(owner):
    secret = {"key": "old", "label": "Old", "kind": "text"}
    apply(owner, [plants(WATERED, hidden=[secret]), record()])
    values = draft(unit="hour", count=8, new_date_field="Last fed", time="08:00")
    result, _ = ask(owner, values, text="Remind me about feeding the plants")
    fields = {f["key"]: f for f in Resource.objects.get(kind="type").body["fields"]}
    # Counting hours needs a clock, so the plain date does not do. Nothing else about the fields changes.
    assert fields["last_time"]["kind"] == "datetime" and fields["last_time"]["label"] == "Last fed"
    assert fields["old"]["hidden"] and list(fields)[:3] == ["title", "watered", "old"]
    assert rule()["date_field"] == "last_time" and rule()["every"]["time"] is None
    assert "“Last fed”" in result["message"]
    assert ChangeSet.objects.count() == 2


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (
            {"schedule": "on_weekdays", "weekdays": ["sunday", "monday", "monday"]},
            {"weekdays": [0, 6], "date_field": None},
        ),
        (
            {"schedule": "birthday_or_anniversary", "days_early": 7},
            {"date_field": "watered", "days_before": 7},
        ),
        ({"schedule": "once_after_a_date", "days_after": 90}, {"offset_days": 90}),
        (
            {"schedule": "once_before_a_date", "weekdays": ["tuesday"], "days_after": 3},
            {"weekdays": [], "offset_days": 0},
        ),
        ({"entries": "newest", "date_says": "due_next", "until_field": "ends"}, {"schedule": "every"}),
    ],
)
def test_parts_of_other_schedules_do_not_spoil_a_plan(owner, values, expected):
    ends = {"key": "ends", "label": "Ends", "kind": "date"}
    apply(owner, [plants(WATERED, ends), record()])
    # The message leaves the times open. Where it names them, its words decide.
    ask(owner, draft(**values), text="Remind me ahead about the plants")
    assert {key: rule()[key] for key in expected} == expected


def test_an_existing_reminder_is_changed_rather_than_repeated(owner):
    apply(owner, [plants(WATERED), record()])
    ask(owner, draft(date_field="watered"))
    key = Resource.objects.get(kind="workflow").key
    with patch("household.agent.call_model", return_value=json.dumps(draft(count=5, replaces=key))):
        run_turn(owner, "Change the reminder for the plants to every 5 days", "second-turn")
    assert rule()["every"]["count"] == 5


def test_a_reminder_about_something_new_starts_with_a_place_for_it(owner):
    apply(owner, [plants(), record()])
    space = {
        "summary": "Started a list",
        "reply": "Here it is.",
        "key": "medicine",
        "definition": {"label": "Medicine", "plural": "Medicines", "title_field": "title", "fields": [TITLE]},
        "title": "Medicines",
    }
    result, model = ask(
        owner, draft(type_key=None), space, text="Remind me to take antibiotics every 8 hours"
    )
    assert model.call_count == 2 and result["change"]
    assert Resource.objects.filter(kind="type", key="medicine").exists()
    assert "ReminderDraft" not in model.call_args.args[0][0]["content"]


def test_the_model_can_only_choose_what_exists(owner):
    apply(owner, [plants(WATERED), record()])
    schema = reminder_schema(describe(owner))
    assert schema["properties"]["type_key"]["anyOf"][0]["enum"] == ["note"]
    assert schema["properties"]["date_field"]["anyOf"][0]["enum"] == ["watered"]
    assert schema["properties"]["replaces"]["anyOf"] == [{"type": "null"}]
    with pytest.raises(ValueError, match="existing collections"):
        ReminderDraft.model_validate(draft(type_key="gone")).to_plan({}, set())
