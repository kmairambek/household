import json
from unittest.mock import patch

import pytest

from household.agent import Plan, run_turn
from household.kernel import KernelError, execute, query_rows, undo
from household.models import ChangeSet, Resource
from household.planning import generation_schema, intent_for, validate_intent
from household_sdk.contracts import Query, UndoRequest
from tests.starter import starter_request


@pytest.fixture(autouse=True)
def local_model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    settings.HOUSEHOLD_ALLOW_SIMULATOR = True


def with_plans(actor, prompt, key, plans):
    with patch("household.agent.call_model", side_effect=[json.dumps(p) for p in plans]):
        return run_turn(actor, prompt, key)


def test_spoken_commands_add_read_update_archive_and_undo(owner):
    execute(owner, starter_request())
    with_plans(
        owner,
        "Could you please add Oat milk to our groceries?",
        "voice-add-oat-milk",
        [
            {
                "summary": "Added oat milk",
                "operations": [
                    {
                        "op": "records.create",
                        "key": "voice_oat_milk",
                        "type_key": "grocery",
                        "data": {"title": "Oat milk", "quantity": "2 cartons", "purchased": False},
                    }
                ],
            }
        ],
    )
    result = with_plans(
        owner,
        "Could you please show our groceries?",
        "voice-show-groceries",
        [
            {"summary": "Read groceries", "queries": [{"type_key": "grocery"}]},
            {"summary": "There are 3 groceries including Oat milk", "operations": []},
        ],
    )
    assert result["change"] is None
    query = {
        "summary": "Find Oat milk",
        "queries": [{"type_key": "grocery", "where": [{"field": "title", "op": "eq", "value": "Oat milk"}]}],
    }
    with_plans(
        owner,
        "Please change the quantity of Oat milk to 3 cartons.",
        "voice-update-oat-milk",
        [
            query,
            {
                "summary": "Updated oat milk",
                "operations": [
                    {"op": "records.update", "key": "voice_oat_milk", "data": {"quantity": "3 cartons"}}
                ],
            },
        ],
    )
    assert Resource.objects.get(key="voice_oat_milk").body["data"]["quantity"] == "3 cartons"
    deleted = with_plans(
        owner,
        "Could you please delete Oat milk from the grocery list?",
        "voice-delete-oat-milk",
        [
            query,
            {
                "summary": "Archived Oat milk; the latest change can be undone",
                "operations": [{"op": "records.archive", "key": "voice_oat_milk"}],
            },
        ],
    )
    assert Resource.objects.get(key="voice_oat_milk").archived is True
    assert query_rows(owner, Query(type_key="grocery"))["total"] == 2
    undo(
        owner,
        deleted["change"]["id"],
        UndoRequest(expected_version=deleted["change"]["version"], idempotency_key="voice-undo-delete"),
    )
    assert not Resource.objects.get(key="voice_oat_milk").archived
    assert query_rows(owner, Query(type_key="grocery"))["total"] == 3


def test_spoken_question_cannot_become_a_delete(owner):
    execute(owner, starter_request())
    bad = {
        "summary": "Wrongly deleted Milk",
        "operations": [{"op": "records.archive", "key": "sample_grocery_0"}],
    }
    with pytest.raises(KernelError) as exc:
        with_plans(owner, "Could you please show our groceries?", "voice-read-no-delete", [bad, bad])
    assert exc.value.code == "read_only_turn"
    assert not Resource.objects.get(key="sample_grocery_0").archived
    assert ChangeSet.objects.count() == 1


def test_archive_requires_unique_observed_key_and_cannot_switch_actions():
    context = {"resources": [{"kind": "type", "key": "grocery", "body": {"fields": []}}]}
    row = {"key": "actual_grocery", "body": {"type_key": "grocery", "data": {"title": "Milk"}}}
    results = [{"result": {"total": 1, "rows": [row], "truncated": False}}]
    schema = generation_schema(Plan.model_json_schema(), context, "archive", results, "archive-voice-key")
    operation = schema["properties"]["operations"]["items"]["anyOf"][0]
    assert operation["properties"]["op"]["const"] == "records.archive"
    assert operation["properties"]["key"]["enum"] == ["actual_grocery"]
    good = Plan.model_validate(
        {"summary": "Archived Milk", "operations": [{"op": "records.archive", "key": "actual_grocery"}]}
    )
    validate_intent(good, "archive", results)
    ambiguous = [{"result": {"total": 2, "rows": [row], "truncated": True}}]
    with pytest.raises(KernelError):
        validate_intent(good, "archive", ambiguous)
    for op in (
        {"op": "records.archive", "key": "invented_id"},
        {"op": "records.restore", "key": "actual_grocery"},
        {"op": "records.update", "key": "actual_grocery", "data": {"title": "Changed"}},
    ):
        with pytest.raises(KernelError):
            validate_intent(
                Plan.model_validate({"summary": "Bad action", "operations": [op]}), "archive", results
            )
    assert intent_for("Could you please delete Milk from groceries?", context) == "archive"
    assert intent_for("Please restore Milk from groceries", context) == "restore_help"


def test_simulator_spoken_add_rename_archive_reuses_exact_records(owner):
    execute(owner, starter_request())
    owner.household.ai_provider, owner.household.ai_model = "mock", "simulator-v1"
    owner.household.save(update_fields=["ai_provider", "ai_model"])
    with patch("household.agent.call_model") as model:
        run_turn(owner, "Could you please add bread to groceries?", "spoken-sim-add")
        run_turn(owner, "Please rename bread to Sourdough in groceries.", "spoken-sim-rename")
        result = run_turn(
            owner, "Could you please delete sourdough from our grocery list?", "spoken-sim-delete"
        )
        model.assert_not_called()
    assert result["change"]["operation_count"] == 1
    assert Resource.objects.get(kind="record", body__data__title="Sourdough").archived
    assert "undo" in result["message"]
