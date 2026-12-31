import json
from unittest.mock import patch

import pytest

from household.agent import run_turn
from household.kernel import KernelError, execute
from household.models import AgentTurn, ChangeSet, Resource
from household_sdk.contracts import ChangeRequest


@pytest.fixture(autouse=True)
def configured(settings):
    settings.AI_PROVIDER = "local"
    settings.AI_MODEL = "test-model"


def test_valid_plan_executes_once_with_durable_retry(owner):
    plan = {"summary": "Set the dark theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}
    with patch("household.agent.call_model", return_value=json.dumps(plan)) as provider:
        first = run_turn(owner, "Use dark mode", "turn-key-one")
        assert run_turn(owner, "Use dark mode", "turn-key-one") == first
        assert provider.call_count == 1
    assert ChangeSet.objects.count() == 1
    assert AgentTurn.objects.get().status == "completed"
    assert Resource.objects.get().body["scheme"] == "dark"


def test_followup_resolves_current_page_and_binds_it_to_retry(owner):
    from tests.sample_space import sample_space

    execute(owner, sample_space(0, "page-followup-setup"))
    page = Resource.objects.get(household=owner.household, kind="page", key="garage")
    plan = {
        "summary": "Renamed this page",
        "page_key": "garage",
        "title": "Family vehicles",
        "blocks": [],
    }
    with patch("household.agent.call_model", return_value=json.dumps(plan)) as provider:
        first = run_turn(
            owner, "Rename this page to Family vehicles", "page-followup-key", current_page_key="garage"
        )
        assert (
            run_turn(
                owner, "Rename this page to Family vehicles", "page-followup-key", current_page_key="garage"
            )
            == first
        )
        assert provider.call_count == 1
        context = json.loads(provider.call_args.args[0][1]["content"])["application_context"]
        assert context["current_page_key"] == "garage"
        with pytest.raises(KernelError) as error:
            run_turn(owner, "Rename this page to Family vehicles", "page-followup-key")
        assert error.value.code == "idempotency_conflict"
    page.refresh_from_db()
    assert page.body["title"] == "Family vehicles"


def test_foreign_current_page_never_reaches_model(owner, another_home):
    from tests.sample_space import sample_space

    execute(another_home, sample_space(0, "foreign-page-setup"))
    with patch("household.agent.call_model") as provider, pytest.raises(KernelError) as error:
        run_turn(owner, "Rename this page", "foreign-page-turn", current_page_key="garage")
    assert error.value.code == "not_found"
    provider.assert_not_called()


def test_invalid_model_plan_never_partially_commits(owner):
    bad = {
        "summary": "Bad plan",
        "operations": [
            {"op": "ui.set_theme", "scheme": "dark"},
            {"op": "records.update", "key": "missing", "data": {"title": "x"}},
        ],
    }
    with patch("household.agent.call_model", return_value=json.dumps(bad)) as provider:
        with pytest.raises(KernelError):
            run_turn(owner, "Do a thing", "turn-key-two")
        assert provider.call_count == 3  # Classification, rejected plan, correction.
    assert Resource.objects.count() == ChangeSet.objects.count() == 0
    assert AgentTurn.objects.get().status == "failed"


def test_cloud_requires_both_operator_and_household_opt_in(owner, settings):
    settings.AI_PROVIDER = "cloud"
    settings.AI_ALLOW_CLOUD = True
    with patch("household.agent.call_model") as provider:
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Hello", "turn-key-three")
        assert exc.value.code == "provider_disabled"
        provider.assert_not_called()


def test_optional_number_feedback_allows_model_correction_without_partial_record(owner):
    from tests.sample_space import sample_space

    execute(owner, sample_space(0, "numeric-feedback-setup"))
    operation = {
        "op": "records.create",
        "key": "new_vehicle",
        "type_key": "vehicle",
        "data": {"name": "Family car", "odometer": ""},
    }
    bad = {"summary": "Add a family car", "operations": [operation]}
    good = {
        "summary": "Added the family car",
        "operations": [{**operation, "data": {"name": "Family car", "odometer": None}}],
    }
    with patch("household.agent.call_model", side_effect=[json.dumps(bad), json.dumps(good)]) as provider:
        result = run_turn(owner, "Add a family car with no mileage yet", "numeric-feedback-turn")
        feedback = provider.call_args_list[1].args[0][-1]["content"]
        assert "JSON number" in feedback and "JSON null" in feedback
    assert result["change"]["version"] == 2
    assert Resource.objects.filter(kind="record", key="new_vehicle").count() == 1


def test_provider_failure_is_generic_and_does_not_retain_prompt(owner):
    with patch("household.agent.call_model", side_effect=RuntimeError("sensitive-provider-detail")):
        with pytest.raises(KernelError) as exc:
            run_turn(owner, "Private request text", "turn-key-four")
    assert "sensitive" not in exc.value.message
    assert "Private request text" not in str(AgentTurn.objects.values().get())


def test_crash_after_commit_recovers_without_second_provider_call(owner):
    request = "Use dark mode"
    key = "turn-key-crash"
    from household.kernel import digest

    AgentTurn.objects.create(
        household=owner.household,
        actor=owner,
        key=key,
        request_hash=digest({"message": request, "actor": owner.id}),
    )
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "agent:" + key,
                "summary": "Set dark mode",
                "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
            }
        ),
        source="agent",
    )
    with patch("household.agent.call_model") as provider:
        result = run_turn(owner, request, key)
        assert result["change"]["version"] == 1
        provider.assert_not_called()


def test_default_homepage_can_be_customized_from_current_page_context(owner):
    draft = {
        "summary": "Created home",
        "page_key": "home",
        "title": "Our home",
        "blocks": [{"kind": "text", "title": "Hello", "text": "Welcome"}],
    }
    with patch("household.agent.call_model", return_value=json.dumps(draft)) as provider:
        result = run_turn(
            owner, "Change this page to a welcome dashboard", "virtual-home-key", current_page_key="home"
        )
    assert result["change"]["operation_count"] == 1
    assert (
        json.loads(provider.call_args.args[0][1]["content"])["application_context"]["current_page_key"]
        == "home"
    )
