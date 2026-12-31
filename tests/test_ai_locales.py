import json
from unittest.mock import patch

import pytest

from household.agent import Plan, run_turn
from household.kernel import KernelError, describe, execute
from household.models import ChangeSet
from household.planning import generation_schema, intent_for
from tests.starter import starter_request


@pytest.mark.parametrize(
    "message,locale,expected",
    [
        ("Сколько продуктов у нас?", "ru", "read"),
        ("Пожалуйста, покажи продукты", "ru", "read"),
        ("Добавь молоко в продукты", "ru", "add"),
        ("Измени количество молока на два", "ru", "update"),
        ("Удали молоко из продуктов", "ru", "archive"),
        ("Создай список книг", "ru", "create_space"),
        ("Set dark theme", "ru", "build"),
        ("¿Cuántos productos tenemos?", "es", "unknown"),
        ("Wie viele Bücher haben wir?", "de", "unknown"),
        ("Бизде канча азык бар?", "ky", "unknown"),
        ("Please do something useful", "en", "unknown"),
    ],
)
def test_locale_intents_have_conservative_unknown_fallback(message, locale, expected):
    context = {"resources": [{"kind": "type", "key": "grocery", "body": {"fields": []}}]}
    assert intent_for(message, context, locale) == expected


@pytest.mark.parametrize(
    "message,locale", [("Сколько продуктов у нас?", "ru"), ("Wie viele Lebensmittel haben wir?", "en")]
)
def test_language_question_cannot_write_even_after_real_read(owner, settings, message, locale):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    settings.HOUSEHOLD_LOCALES = ["en", "ru"]
    owner.household.locale = locale
    owner.household.save(update_fields=["locale"])
    execute(owner, starter_request())
    malicious = {
        "summary": "Unauthorized inferred action",
        "operations": [{"op": "ui.set_theme", "scheme": "dark"}],
    }
    captured = []
    plans = iter(
        [
            {"summary": "Read current data", "queries": [{"type_key": "grocery", "aggregate": "count"}]},
            malicious,
            malicious,
        ]
    )

    def model(messages, config):
        if config["schema"].get("title") == "IntentDecision":
            return json.dumps({"intent": "read", "explicit_change": False})
        captured.append(config["schema"])
        assert f"locale {locale}" in messages[0]["content"]
        return json.dumps(next(plans))

    with patch("household.agent.call_model", side_effect=model), pytest.raises(KernelError) as error:
        run_turn(owner, message, "unknown-turn-no-writes")
    assert error.value.code == "read_only_turn"
    assert ChangeSet.objects.count() == 1
    assert all(schema["properties"]["operations"]["maxItems"] == 0 for schema in captured)


def test_model_grammar_never_exposes_file_capabilities(owner):
    schema = generation_schema(
        Plan.model_json_schema(), describe(owner), "build", [], "build-grammar-no-files"
    )
    assert "files.attach" not in json.dumps(schema)
    assert "files.archive" not in json.dumps(schema)


def test_changeset_budget_counts_utf8_bytes_before_any_mutation(owner):
    from household_sdk.contracts import ChangeRequest

    operations = [
        {
            "op": "schema.put_type",
            "key": "notes",
            "definition": {
                "label": "Note",
                "plural": "Notes",
                "title_field": "title",
                "fields": [{"key": "title", "label": "Title", "kind": "text"}],
            },
        },
        *[
            {
                "op": "records.create",
                "key": f"note_{index}",
                "type_key": "notes",
                "data": {"title": "Я" * 3000},
            }
            for index in range(39)
        ],
    ]
    request = ChangeRequest.model_validate(
        {
            "expected_version": 0,
            "idempotency_key": "utf8-bounded-change",
            "summary": "Localized notes",
            "operations": operations,
        }
    )
    assert len(request.model_dump_json()) < 200000 < len(request.model_dump_json().encode("utf-8"))
    with pytest.raises(KernelError) as error:
        execute(owner, request)
    assert error.value.code == "budget_exceeded"
    assert not ChangeSet.objects.exists()


def test_model_receives_readable_utf8_request_context_and_tool_results(owner, settings):
    from household_sdk.contracts import ChangeRequest

    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"
    settings.HOUSEHOLD_LOCALES = ["en", "ru"]
    owner.household.locale = "ru"
    owner.household.save(update_fields=["locale"])
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "russian-labels",
                "summary": "Русская библиотека",
                "operations": [
                    {
                        "op": "schema.put_type",
                        "key": "books",
                        "definition": {
                            "label": "Книга",
                            "plural": "Книги",
                            "title_field": "title",
                            "fields": [{"key": "title", "label": "Название", "kind": "text"}],
                        },
                    },
                    {
                        "op": "records.create",
                        "key": "hobbit",
                        "type_key": "books",
                        "data": {"title": "Хоббит"},
                    },
                ],
            }
        ),
    )
    captured = []
    plans = iter(
        [
            {"summary": "Читаю книги", "queries": [{"type_key": "books"}]},
            {"summary": "В списке одна книга: Хоббит", "operations": []},
        ]
    )

    def model(messages, config):
        captured.append([dict(message) for message in messages])
        return json.dumps(next(plans), ensure_ascii=False)

    prompt = "Покажи книги"
    with patch("household.agent.call_model", side_effect=model):
        result = run_turn(owner, prompt, "russian-utf8-prompt")
    assert result["change"] is None
    assert prompt in captured[0][1]["content"]
    assert "Книга" in captured[0][1]["content"]
    assert "Хоббит" in captured[1][-1]["content"]
    assert "\\u04" not in captured[0][1]["content"] + captured[1][-1]["content"]
