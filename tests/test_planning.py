import json
from unittest.mock import patch

import pytest

from household.agent import Plan, run_turn
from household.kernel import KernelError
from household.models import ChangeSet, Resource
from household.planning import AppDraft, generation_schema, intent_for, validate_intent

CONTEXT = {
    "resources": [
        {
            "kind": "type",
            "key": "books",
            "body": {
                "label": "Book",
                "plural": "Books",
                "title_field": "title",
                "fields": [
                    {"key": "title", "label": "Title", "kind": "text", "required": True, "options": []},
                    {"key": "rating", "label": "Rating", "kind": "number", "required": False, "options": []},
                ],
            },
        }
    ]
}


def test_read_only_generation_removes_write_grammar_and_rejects_mutation():
    schema = generation_schema(Plan.model_json_schema(), CONTEXT, "read", [], "request-key-one")
    assert schema["properties"]["operations"]["maxItems"] == 0
    assert "CreateRecord" not in schema["$defs"] and "PutQuery" not in schema["$defs"]
    assert schema["properties"]["queries"]["minItems"] == 1
    plan = Plan.model_validate(
        {
            "summary": "Wrongly saved a count",
            "operations": [
                {
                    "op": "query.save",
                    "key": "count_books",
                    "definition": {"type_key": "books", "aggregate": "count"},
                }
            ],
        }
    )
    with pytest.raises(KernelError) as exc:
        validate_intent(plan, "read", [])
    assert exc.value.code == "read_only_turn"


def test_existing_record_grammar_uses_actual_numeric_fields_and_observed_keys():
    schema = generation_schema(Plan.model_json_schema(), CONTEXT, "add", [], "request-key-one")
    create = schema["properties"]["operations"]["items"]["anyOf"][0]
    assert create["properties"]["data"]["properties"]["rating"] == {
        "anyOf": [{"type": "number", "minimum": -1e15, "maximum": 1e15}, {"type": "null"}]
    }
    assert create["properties"]["data"]["required"] == ["title"]
    assert create["properties"]["type_key"]["const"] == "books"
    results = [
        {
            "result": {
                "rows": [
                    {"key": "actual_book_42", "body": {"type_key": "books", "data": {"title": "A book"}}}
                ]
            }
        }
    ]
    schema = generation_schema(Plan.model_json_schema(), CONTEXT, "update", results, "request-key-two")
    update = schema["properties"]["operations"]["items"]["anyOf"][0]
    assert update["properties"]["key"]["enum"] == ["actual_book_42"]
    bad = Plan.model_validate(
        {
            "summary": "Invented key",
            "operations": [{"op": "records.update", "key": "guessed_book_key", "data": {"rating": 5}}],
        }
    )
    with pytest.raises(KernelError) as exc:
        validate_intent(bad, "update", results)
    assert exc.value.code == "unobserved_record"


def test_data_question_cannot_become_a_saved_query(owner, settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    plan = {
        "summary": "Set theme instead of answering",
        "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
    }
    with patch("household.agent.call_model", return_value=json.dumps(plan)):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "How many books are there?", "read-question-guard")
    assert exc.value.code == "read_only_turn"
    assert not ChangeSet.objects.exists()


def test_record_intent_does_not_capture_theme_or_schema_configuration():
    assert intent_for("Set the rating of a book to 5", CONTEXT) == "update"
    assert intent_for("Set dark theme", CONTEXT) == "build"
    assert intent_for("Add a rating field", CONTEXT) == "build"
    assert intent_for("Add a book to the list", CONTEXT) == "add"


def test_app_draft_compiles_type_and_bound_views_atomically(owner, settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    draft = {
        "summary": "Created the reading list",
        "key": "books",
        "title": "Reading list",
        "definition": {
            "label": "Book",
            "plural": "Books",
            "title_field": "title",
            "fields": [{"key": "title", "label": "Title", "kind": "text", "required": True}],
        },
    }
    with patch("household.agent.call_model", return_value=json.dumps(draft)) as model:
        result = run_turn(owner, "Create a reading list with a table and form", "draft-create-list")
    assert result["change"]["operation_count"] == 2
    page = Resource.objects.get(kind="page")
    assert [c["kind"] for c in page.body["components"]] == ["table", "form"]
    assert all(c["type_key"] == "books" and c["query_key"] is None for c in page.body["components"])
    assert "PutQuery" not in model.call_args.args[1]["schema"]["$defs"]
    assert ChangeSet.objects.count() == 1
    assert intent_for("Create a reading list with a page", CONTEXT) == "build"
    with pytest.raises(ValueError):
        AppDraft.model_validate(
            {**draft, "views": [{"kind": "table", "title": "Books", "fields": ["invented_field"]}]}
        )


def test_spoken_archive_search_uses_case_insensitive_title_and_rejects_ambiguity(owner):
    from household.agent import read_for_agent
    from household.kernel import execute
    from household.planning import archive_rows
    from household_sdk.contracts import ChangeRequest, Query

    schema = generation_schema(Plan.model_json_schema(), CONTEXT, "archive", [], "voice-delete-lookup")
    lookup = schema["properties"]["queries"]["items"]["anyOf"][0]
    predicate = lookup["properties"]["where"]["items"]["properties"]
    assert predicate["field"]["const"] == "title"
    assert predicate["op"]["const"] == "contains"
    assert lookup["properties"]["where"]["maxItems"] == 1
    assert lookup["properties"]["aggregate"] == {"type": "null"}
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "voice-lookup-seed",
                "summary": "Books",
                "operations": [
                    {"op": "schema.put_type", "key": "books", "definition": CONTEXT["resources"][0]["body"]},
                    {
                        "op": "records.create",
                        "key": "hobbit",
                        "type_key": "books",
                        "data": {"title": "The Hobbit"},
                    },
                    {
                        "op": "records.create",
                        "key": "hobbit_notes",
                        "type_key": "books",
                        "data": {"title": "The Hobbit notes"},
                    },
                ],
            }
        ),
    )
    results = read_for_agent(
        owner,
        [
            Query.model_validate(
                {
                    "type_key": "books",
                    "where": [{"field": "title", "op": "contains", "value": "the hobbit"}],
                }
            )
        ],
    )
    assert results[0]["result"]["total"] == 2  # speech casing cannot hide either match
    assert archive_rows(results) == []  # no silent first-row deletion
