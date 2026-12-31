import json
from unittest.mock import patch

import httpx
import pytest
from django.contrib.auth import get_user_model

from household.agent import (
    probe_provider,
    provider_info,
    read_for_agent,
    run_turn,
    turn_history,
    validate_provider_selection,
)
from household.kernel import KernelError, execute
from household.models import AgentTurn, ChangeSet, Member, Resource
from household_sdk.contracts import ChangeRequest, Query
from tests.starter import starter_request


@pytest.fixture(autouse=True)
def provider_settings(settings):
    settings.AI_PROVIDER = "local"
    settings.AI_MODEL = "small-local"
    settings.AI_LOCAL_MODELS = ["small-local", "larger-local"]
    settings.AI_CLOUD_MODELS = ["remote-model"]
    settings.AI_LOCAL_BASE_URL = "http://localhost:11434/v1"
    settings.AI_CLOUD_BASE_URL = "https://provider.example/v1"
    settings.AI_ALLOW_CLOUD = True
    settings.HOUSEHOLD_ALLOW_SIMULATOR = True


def simulator(owner):
    owner.household.ai_provider, owner.household.ai_model = "mock", "simulator-v1"
    owner.household.save(update_fields=["ai_provider", "ai_model"])


def member(owner, role="member"):
    return Member.objects.create(
        household=owner.household, user=get_user_model().objects.create_user("child"), role=role
    )


def notes(owner):
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "seed-notes-0001",
                "summary": "Create notes",
                "operations": [
                    {
                        "op": "schema.put_type",
                        "key": "notes",
                        "definition": {
                            "label": "Note",
                            "plural": "Notes",
                            "title_field": "title",
                            "policy": {"read": "household", "write": "household"},
                            "fields": [
                                {"key": "title", "label": "Title", "kind": "text", "required": True},
                                {
                                    "key": "secret",
                                    "label": "Private adult note",
                                    "kind": "text",
                                    "read": "adults",
                                },
                            ],
                        },
                    },
                    {
                        "op": "records.create",
                        "key": "note_one",
                        "type_key": "notes",
                        "data": {"title": "Milk", "secret": "never-send-this-to-child"},
                    },
                    {
                        "op": "records.create",
                        "key": "private_note",
                        "type_key": "notes",
                        "visibility": "private",
                        "data": {"title": "Owner private record"},
                    },
                ],
            }
        ),
    )


def test_simulator_full_create_add_query_update_and_retry(owner):
    simulator(owner)
    with patch("household.agent.call_model") as network:
        create = run_turn(owner, "Create a grocery list", "sim-create-one")
        assert create["simulator"] is True
        assert create["change"]["operation_count"] == 2
        add = run_turn(owner, "Add milk to grocery list", "sim-add-one")
        assert run_turn(owner, "Add milk to grocery list", "sim-add-one") == add
        query = run_turn(owner, "Show groceries", "sim-show-one")
        assert "1 visible groceries" in query["message"] and "milk" in query["message"]
        result = run_turn(owner, "Mark milk bought in groceries", "sim-update-one")
        assert result["change"]["operation_count"] == 1
        assert Resource.objects.get(kind="record").body["data"]["bought"] is True
        assert ChangeSet.objects.count() == 3
        network.assert_not_called()


@pytest.mark.parametrize("page", ["reading list", "task list", "meal planner"])
def test_simulator_templates_create_usable_bound_forms(owner, page):
    simulator(owner)
    result = run_turn(owner, f"Create a {page}", "sim-template-one")
    assert result["change"]["operation_count"] == 2
    page_resource = Resource.objects.get(kind="page")
    typ = Resource.objects.get(kind="type")
    assert all(component["type_key"] == typ.key for component in page_resource.body["components"])


def test_simulator_unsupported_request_is_honest_without_mutation(owner):
    simulator(owner)
    result = run_turn(owner, "Write a program and pay our electricity bill", "sim-unsupported-one")
    assert result["change"] is None
    assert "Use Ollama" in result["message"]
    assert not ChangeSet.objects.exists()


def test_simulator_reuses_seeded_household_schema_without_duplicate_lists(owner):
    execute(owner, starter_request())
    simulator(owner)
    shown = run_turn(owner, "Show groceries", "seeded-show-groceries")
    assert "2 visible groceries" in shown["message"] and "Milk" in shown["message"]
    added = run_turn(owner, "Add bread to groceries", "seeded-add-bread")
    assert added["change"]["operation_count"] == 1
    bread = Resource.objects.get(kind="record", body__data__title="bread")
    assert bread.body["type_key"] == "grocery"
    assert bread.body["data"]["purchased"] is False
    marked = run_turn(owner, "Mark Milk bought in groceries", "seeded-mark-milk")
    assert marked["change"]["operation_count"] == 1
    assert Resource.objects.get(key="sample_grocery_0").body["data"]["purchased"] is True
    assert run_turn(owner, "Create a grocery list", "seeded-create-existing")["change"] is None
    assert Resource.objects.filter(kind="type").count() == 4
    assert Resource.objects.filter(kind="page").count() == 4
    run_turn(owner, "Mark Water the plants completed in tasks", "seeded-mark-task")
    assert Resource.objects.get(key="sample_task_0").body["data"]["completed"] is True


def test_simulator_ambiguous_existing_lists_do_not_create_or_change_records(owner):
    execute(owner, starter_request())
    simulator(owner)
    from household.simulator import TEMPLATES, template_operations

    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 1,
                "idempotency_key": "second-grocery-list",
                "summary": "Second list",
                "operations": template_operations("groceries", TEMPLATES["groceries"]),
            }
        ),
    )
    before = Resource.objects.count()
    result = run_turn(owner, "Add bread to groceries", "ambiguous-groceries")
    assert result["change"] is None and "more than one" in result["message"]
    assert Resource.objects.count() == before


def test_real_model_reads_current_records_then_uses_actual_key_for_update(owner):
    notes(owner)
    child = member(owner)
    replies = [
        {
            "summary": "Find milk",
            "queries": [{"type_key": "notes", "where": [{"field": "title", "op": "eq", "value": "Milk"}]}],
        },
        {
            "summary": "Renamed milk",
            "operations": [{"op": "records.update", "key": "note_one", "data": {"title": "Oat milk"}}],
        },
    ]
    with patch("household.agent.call_model", side_effect=[json.dumps(p) for p in replies]) as model:
        result = run_turn(child, "Rename Milk to Oat milk", "real-read-write-one")
    sent = json.dumps(model.call_args.args[0])
    assert "note_one" in sent
    assert "never-send-this-to-child" not in sent and "Owner private record" not in sent
    assert result["change"]["version"] == 2
    assert Resource.objects.get(key="note_one").body["data"]["title"] == "Oat milk"


def test_viewer_can_ask_data_questions_but_cannot_apply_model_writes(owner):
    notes(owner)
    viewer = member(owner, "viewer")
    replies = [
        {"summary": "Count notes", "queries": [{"type_key": "notes", "aggregate": "count"}]},
        {"summary": "There is one note", "operations": []},
    ]
    with patch("household.agent.call_model", side_effect=[json.dumps(p) for p in replies]):
        assert run_turn(viewer, "Count notes", "viewer-count-one")["change"] is None
    with patch(
        "household.agent.call_model",
        side_effect=[json.dumps({"summary": "Read notes", "queries": [{"type_key": "notes"}]})]
        + [
            json.dumps(
                {
                    "summary": "Change title",
                    "operations": [{"op": "records.update", "key": "note_one", "data": {"title": "Changed"}}],
                }
            )
        ]
        * 2,
    ):
        with pytest.raises(KernelError) as exc:
            run_turn(viewer, "Change title", "viewer-write-one")
    assert exc.value.code == "forbidden"
    assert Resource.objects.get(key="note_one").body["data"]["title"] == "Milk"


def test_model_cannot_mix_reads_and_mutations_or_read_other_household(owner, another_home):
    notes(owner)
    mixed = {
        "summary": "Mixed",
        "queries": [{"type_key": "notes"}],
        "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
    }
    with patch("household.agent.call_model", return_value=json.dumps(mixed)):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Mixed request", "mixed-plan-one")
    assert exc.value.code == "invalid_plan"
    assert ChangeSet.objects.count() == 1
    with pytest.raises(KernelError):
        read_for_agent(another_home, [Query(type_key="notes")])


def test_external_provider_receives_no_record_data_or_local_history(owner):
    notes(owner)
    AgentTurn.objects.create(
        household=owner.household,
        actor=owner,
        key="previous-turn",
        request_hash="a" * 64,
        status="completed",
        result={"message": "private-local-history"},
    )
    owner.household.ai_provider, owner.household.ai_model, owner.household.cloud_enabled = (
        "cloud",
        "remote-model",
        True,
    )
    owner.household.save()
    without_preview(owner)
    request = {"summary": "Read records", "queries": [{"type_key": "notes"}]}
    with patch("household.agent.call_model", return_value=json.dumps(request)) as model:
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Show notes", "cloud-query-one")
    assert exc.value.code == "cloud_read_disabled"
    sent = json.dumps(model.call_args.args[0])
    assert (
        "never-send-this-to-child" not in sent
        and "Owner private record" not in sent
        and "private-local-history" not in sent
    )
    assert ChangeSet.objects.count() == 1


def without_preview(*members):
    """These tests are about what is sent, not about the screen that shows it first."""
    for person in members:
        person.ai_preview = False
        person.save(update_fields=["ai_preview"])


def enable_cloud_records(owner):
    home = owner.household
    home.ai_provider, home.ai_model = "cloud", "remote-model"
    home.cloud_enabled = home.cloud_records_enabled = True
    home.save(update_fields=["ai_provider", "ai_model", "cloud_enabled", "cloud_records_enabled"])


def test_cloud_record_consent_allows_scoped_update_without_private_or_sealed_values(owner):
    notes(owner)
    child = member(owner)
    typ = Resource.objects.get(kind="type", key="notes")
    typ.body["fields"][1]["sealed"] = True
    typ.save()
    enable_cloud_records(owner)
    without_preview(child)
    plans = [
        {"summary": "Find milk", "queries": [{"type_key": "notes"}]},
        {
            "summary": "Rename milk",
            "operations": [{"op": "records.update", "key": "note_one", "data": {"title": "Oat milk"}}],
        },
    ]
    captured = []

    def model(messages, config):
        captured.append(json.dumps(messages))
        return json.dumps(plans[len(captured) - 1])

    with patch("household.agent.call_model", side_effect=model):
        result = run_turn(child, "Rename Milk to Oat milk", "cloud-opt-in-update")
    assert result["change"]["version"] == 2
    assert "Milk" in captured[-1]
    assert "never-send-this-to-child" not in captured[-1]
    assert "Owner private record" not in captured[-1]
    assert Resource.objects.get(key="note_one").body["data"]["title"] == "Oat milk"
    with pytest.raises(KernelError):
        read_for_agent(
            owner,
            [Query(type_key="notes", where=[{"field": "secret", "op": "eq", "value": "x"}])],
            cloud=True,
        )


def test_cloud_record_consent_revocation_during_model_call_prevents_read_and_commit(owner):
    notes(owner)
    enable_cloud_records(owner)
    without_preview(owner)

    def model(*args):
        owner.household.cloud_records_enabled = False
        owner.household.save(update_fields=["cloud_records_enabled"])
        return json.dumps({"summary": "Read", "queries": [{"type_key": "notes"}]})

    with patch("household.agent.call_model", side_effect=model):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Show notes", "cloud-revoked-in-flight")
    assert exc.value.code == "provider_changed"
    assert ChangeSet.objects.count() == 1


def test_household_model_selection_is_isolated_and_catalog_allowlisted(owner, another_home, settings):
    owner.household.ai_provider, owner.household.ai_model = "local", "larger-local"
    owner.household.save()
    assert provider_info(owner)["model"] == "larger-local"
    assert provider_info(another_home)["model"] == "small-local"
    assert settings.AI_MODEL == "small-local"
    with pytest.raises(KernelError):
        validate_provider_selection("local", "arbitrary-uninstalled-model")
    with pytest.raises(KernelError):
        validate_provider_selection("inherit", "larger-local")
    settings.HOUSEHOLD_ALLOW_SIMULATOR = False
    with pytest.raises(KernelError):
        validate_provider_selection("mock", "simulator-v1")


def test_provider_probe_checks_available_models_and_does_not_send_context(owner):
    requested = []

    def handler(request):
        requested.append((request.url.path, request.content))
        return httpx.Response(
            200,
            json={"models": [{"name": "small-local"}]}
            if request.url.path.endswith("tags")
            else {"model_info": {}},
        )

    with patch(
        "household.agent.httpx.Client", return_value=httpx.Client(transport=httpx.MockTransport(handler))
    ):
        result = probe_provider(owner)
    assert result["ready"] and result["available_models"] == ["small-local"]
    assert [path for path, _ in requested] == ["/api/tags", "/api/show"]
    assert b"Test home" not in b"".join(body for _, body in requested)


def test_probe_reports_missing_model_and_requires_owner(owner):
    with patch(
        "household.agent.httpx.Client",
        return_value=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"models": []}))
        ),
    ):
        assert probe_provider(owner)["status"] == "not_installed"
    with pytest.raises(KernelError) as exc:
        probe_provider(member(owner))
    assert exc.value.code == "forbidden"


def test_turn_history_is_scoped_to_member_and_recoverable_on_another_device(owner, another_home):
    simulator(owner)
    result = run_turn(owner, "Create a task list", "history-created-one")
    fresh = Member.objects.select_related("household").get(pk=owner.pk)
    assert turn_history(fresh)[0]["message"] == result["message"]
    assert turn_history(another_home) == []
    assert turn_history(member(owner)) == []


def test_role_revocation_hides_prior_answers_in_history_replay_and_model_context(owner):
    with patch("household.agent.call_model", return_value=json.dumps({"summary": "adult-private-answer"})):
        assert run_turn(owner, "Private question", "private-answer-one")["message"] == "adult-private-answer"
    Member.objects.filter(pk=owner.pk).update(role="member")
    assert turn_history(owner) == []
    with patch("household.agent.call_model") as provider:
        replay = run_turn(owner, "Private question", "private-answer-one")
        assert replay["history_redacted"] is True
        assert "adult-private-answer" not in json.dumps(replay)
        provider.assert_not_called()
    with patch(
        "household.agent.call_model", return_value=json.dumps({"summary": "Public answer"})
    ) as provider:
        run_turn(owner, "Another question", "private-answer-two")
        assert "adult-private-answer" not in json.dumps(provider.call_args.args[0])


def test_role_revocation_during_generation_prevents_answer_and_mutations(owner):
    notes(owner)

    def revoke(messages, config):
        Member.objects.filter(pk=owner.pk).update(role="member")
        return json.dumps(
            {
                "summary": "adult-private-answer",
                "operations": [{"op": "records.update", "key": "note_one", "data": {"title": "New title"}}],
            }
        )

    with patch("household.agent.call_model", side_effect=revoke):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Read and edit", "revoke-during-turn")
    assert exc.value.code == "permissions_changed"
    assert "adult-private-answer" not in exc.value.message
    assert Resource.objects.get(key="note_one").body["data"]["title"] == "Milk"
    assert turn_history(owner) == []


def test_cloud_consent_revocation_during_generation_prevents_commit(owner):
    owner.household.ai_provider, owner.household.ai_model, owner.household.cloud_enabled = (
        "cloud",
        "remote-model",
        True,
    )
    owner.household.save()
    without_preview(owner)

    def revoke(messages, config):
        owner.household.cloud_enabled = False
        owner.household.save()
        return json.dumps(
            {"summary": "Set dark theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}
        )

    with patch("household.agent.call_model", side_effect=revoke):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Use dark mode", "revoke-cloud-consent")
    assert exc.value.code == "provider_changed"
    assert not ChangeSet.objects.exists()
