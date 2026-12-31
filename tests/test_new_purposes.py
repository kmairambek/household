"""Starting something new with the assistant: routing, compilation and honesty."""

import json
from unittest.mock import patch

import pytest
from test_kernel import apply, make_type

from household.agent import Plan, keep_hidden, resolve_intent, run_turn
from household.kernel import describe
from household.models import ChangeSet, Resource
from household.planning import names_configuration
from household.space_drafts import SpaceDraft
from household.telegram_messages import message

LIVE = {"simulator": False}
EMPTY = {"resources": []}
USED = {"resources": [{"kind": "type"}]}


@pytest.fixture(autouse=True)
def local_model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"


def decide(text, context, answer, locale="en"):
    raw = json.dumps({"intent": answer, "explicit_change": False})
    with patch("household.agent.call_model", return_value=raw) as model:
        return resolve_intent(text, context, locale, LIVE), model.called


def draft(**changes):
    field = {"key": "name", "label": "Name", "kind": "text", "required": True}
    return {
        "summary": "Started a list",
        "reply": "Done.",
        "key": "plants",
        "definition": {"label": "Plant", "plural": "Plants", "title_field": "name", "fields": [field]},
        "title": "Plants",
        **changes,
    }


def test_a_stated_need_starts_a_collection_without_a_second_flag():
    assert decide("We keep forgetting our jabs, somewhere to note them would help", EMPTY, "create") == (
        "create_space",
        True,
    )


def test_a_making_word_starts_something_new_unless_it_names_the_app():
    assert decide("Track our runs", EMPTY, "read") == ("create_space", False)
    assert decide("Track our runs", USED, "read")[0] == "create_space"
    assert decide("Make the milk one urgent", USED, "update")[0] == "build"
    assert decide("Use dark mode", USED, "create") == ("build", False)
    assert names_configuration("Настрой страницу", "ru") and not names_configuration("Веди учёт книг", "ru")


@pytest.mark.parametrize("answer", ["read", "unknown", "update", "add", "archive", "build"])
def test_only_create_skips_the_explicit_request_check(answer):
    expected = "read" if answer == "read" else "unknown"
    assert decide("Somebody mentioned plants yesterday", USED, answer)[0] == expected


def test_new_collection_ends_with_a_table_and_a_form_and_says_who_sees_it(owner):
    with patch("household.agent.call_model", return_value=json.dumps(draft(icon="leaf", blocks=[]))) as model:
        # The web app sends the open page. It must not turn this into a homepage redesign.
        result = run_turn(owner, "Track our plants", "start-plants-key", current_page_key="home")
    schema = model.call_args.args[1]["schema"]
    assert "hidden" not in schema["$defs"]["DraftField"]["properties"]
    assert result["change"]["operation_count"] == 2
    assert result["message"].endswith(message("visible_household", locale="en"))
    page = Resource.objects.get(kind="page").body
    assert page["icon"] == "leaf" and {c["kind"] for c in page["components"]} == {"table", "form"}


def test_an_existing_name_is_reused_and_a_removed_key_is_not(owner):
    apply(owner, [{**make_type(), "key": "plants"}])
    raw = draft()
    raw["definition"].update(label="Note", plural="Notes")
    chosen = json.dumps({"intent": "create", "explicit_change": False})
    with patch("household.agent.call_model", side_effect=[chosen, json.dumps(raw)]):
        result = run_turn(owner, "Track our notes", "same-name-key")
    assert result["change"] is None and "Notes" in result["message"] and "Done." not in result["message"]
    apply(owner, [{"op": "config.archive", "kind": "type", "key": "plants"}])
    with patch("household.agent.call_model", return_value=json.dumps(draft())):
        run_turn(owner, "Track our plants", "removed-key-key")
    assert set(Resource.objects.filter(archived=False).values_list("kind", "key")) == {
        ("type", "plants_2"),
        ("page", "plants_2"),
    }


def test_a_question_in_an_empty_household_answers_without_looking_anything_up(owner):
    reply = {"summary": "Nothing saved", "reply": "Nothing is saved yet.", "operations": [], "queries": []}
    with patch("household.agent.call_model", return_value=json.dumps(reply)) as model:
        result = run_turn(owner, "How many films did we watch?", "empty-question-key")
    schema = model.call_args.args[1]["schema"]
    assert schema["properties"]["queries"]["maxItems"] == schema["properties"]["operations"]["maxItems"] == 0
    assert result["change"] is None and not ChangeSet.objects.exists()


def test_hidden_fields_stay_out_of_sight_and_survive_a_redeclaration(owner):
    title = {"key": "title", "label": "Title", "kind": "text", "required": True}
    secret = {"key": "old", "label": "Old field", "kind": "text", "hidden": True}
    apply(owner, [make_type(fields=[title, secret])])
    types = {r["key"]: r["body"] for r in describe(owner)["resources"]}
    plan = Plan.model_validate({"summary": "Add", "operations": [make_type(fields=[title])]})
    assert [f.key for f in keep_hidden(plan, types).operations[0].definition.fields] == ["title", "old"]
    reply = {"summary": "Hello", "reply": "Hello.", "operations": [], "queries": []}
    with patch("household.agent.call_model", return_value=json.dumps(reply)) as model:
        run_turn(owner, "What do we keep?", "hidden-context-key")
    assert "Old field" not in str(model.call_args)


def test_an_unknown_icon_never_blocks_a_collection():
    plan = SpaceDraft.model_validate(draft(icon="unicorn")).to_plan(EMPTY, {})
    assert plan["operations"][1]["definition"]["icon"] is None
