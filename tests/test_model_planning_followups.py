import json
from unittest.mock import patch

import pytest

from household.agent import Plan, resolve_intent, run_turn
from household.models import ChangeSet
from household.planning import generation_schema, intent_for


def test_full_answer_is_not_limited_to_audit_title(owner, settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    reply = "Это полный ответ с объяснением. " * 20
    with patch(
        "household.agent.call_model",
        return_value=json.dumps(
            {
                "summary": "Включена тёмная тема",
                "reply": reply,
                "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
            }
        ),
    ):
        result = run_turn(owner, "Use dark mode", "long-answer-title")
    assert result["message"] == reply
    assert ChangeSet.objects.get().summary == "Включена тёмная тема"
    schema = generation_schema(Plan.model_json_schema(), {"resources": []}, "build", [], "long-answer-title")
    assert "reply" in schema["required"]


def test_russian_entity_request_is_configuration_not_record_insertion():
    context = {"resources": [{"kind": "type"}]}
    assert (
        intent_for(
            "Я хочу добавить новую сущность обязательные платежи в бюджет и изменить главную страницу",
            context,
            "ru",
        )
        == "build"
    )


@pytest.mark.parametrize("text", ["выполни", "подтверждаю", "do it", "How many records are there?"])
def test_confirmation_and_direct_questions_cannot_gain_write_intent(text):
    with patch("household.agent.call_model") as model:
        assert resolve_intent(text, {"resources": []}, "ru", {"simulator": False}) in {"read", "unknown"}
    model.assert_not_called()


def test_natural_language_classification_is_separate_from_record_context():
    with patch(
        "household.agent.call_model", return_value=json.dumps({"intent": "build", "explicit_change": True})
    ) as model:
        assert (
            resolve_intent(
                "Мне нужна новая страница для бюджета",
                {"resources": [], "secret": "not-for-classifier"},
                "ru",
                {"simulator": False},
            )
            == "build"
        )
    assert "not-for-classifier" not in str(model.call_args)
    with patch(
        "household.agent.call_model", return_value=json.dumps({"intent": "build", "explicit_change": False})
    ):
        assert (
            resolve_intent("Something ambiguous", {"resources": []}, "en", {"simulator": False}) == "unknown"
        )


def test_empty_page_build_gets_one_correction_and_compact_context(owner, settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    from household.agent import run_turn

    empty = {"summary": "No change", "reply": "Ready.", "page_key": "home", "title": "Home", "blocks": []}
    valid = {**empty, "blocks": [{"kind": "text", "title": "Welcome", "text": "Hello"}]}
    with patch("household.agent.call_model", side_effect=[json.dumps(empty), json.dumps(valid)]) as provider:
        result = run_turn(owner, "Build a homepage with a welcome note", "empty-page-correction")
    assert result["change"]["operation_count"] == 1
    assert provider.call_count == 2
    messages, config = provider.call_args.args
    assert "empty" not in config["schema"].get("title", "").lower()
    assert "daily_totals" not in json.dumps(config["schema"])
    assert len(messages[0]["content"]) < 2000
    context = json.loads(messages[1]["content"])["application_context"]
    assert "resources" not in context and "types" in context
