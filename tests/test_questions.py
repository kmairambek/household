"""One question back: who may answer it, for how long, and what the model is told."""

import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from test_kernel import apply, make_type

from household.agent import run_turn, turn_history
from household.kernel import KernelError
from household.models import AgentTurn, ChangeSet, HeldDraft, Member, Resource
from household.planning import names_nothing
from household.telegram_messages import message


@pytest.fixture(autouse=True)
def local_model(settings):
    settings.AI_PROVIDER, settings.AI_MODEL = "local", "test-model"


def space(**changes):
    fields = [{"key": "name", "label": "Name", "kind": "text", "required": True}]
    return {
        "summary": "Started a list",
        "reply": "Done.",
        "key": "bikes",
        "definition": {"label": "Bike", "plural": "Bikes", "title_field": "name", "fields": fields},
        "title": "Bikes",
        **changes,
    }


def model(*answers):
    return patch("household.agent.call_model", side_effect=[json.dumps(a) for a in answers])


@pytest.mark.parametrize(
    ("text", "locale", "empty"),
    [
        ("Create a new list", "en", True),
        ("Please make me a tracker.", "en", True),
        ("Remind me", "en", True),
        ("Создай новый список", "ru", True),
        ("Напомни мне", "ru", True),
        ("Create a list of bikes", "en", False),
        ("Remind me about the bins", "en", False),
        ("Напоминай нам про счётчики", "ru", False),
        ("a", "en", False),
        ("ok", "en", False),
    ],
)
def test_a_command_without_a_subject_is_recognised(text, locale, empty):
    assert names_nothing(text, locale) is empty


def test_an_empty_command_is_asked_about_without_a_model_and_the_answer_finishes_it(owner):
    with model() as calls:
        asked = run_turn(owner, "Create a new list", "question-one", current_page_key="home")
    assert not calls.called and asked["change"] is None
    assert asked["message"] == message("ask_what_to_keep", locale="en")
    held = HeldDraft.objects.get(purpose="question")
    assert timedelta(minutes=9) < held.expires_at - timezone.now() <= timedelta(minutes=10)
    with model(space()) as calls:
        done = run_turn(owner, "Our bikes", "answer-one", answers=asked["question"]["id"])
    prompt = json.loads(calls.call_args.args[0][1]["content"])
    # Nothing was drafted yet, so both messages are one request.
    assert prompt["request"] == "Create a new list\nOur bikes" and "your_draft" not in prompt
    assert "question" not in prompt["response_schema"]["properties"]
    assert done["change"]["operation_count"] == 2 and not HeldDraft.objects.exists()


def test_the_models_question_keeps_its_draft_and_applies_nothing(owner):
    unsure = space(question="Whose bikes?")
    with model({"intent": "create", "explicit_change": False}, unsure):
        asked = run_turn(owner, "We need somewhere for the bikes", "question-two")
    assert asked["message"] == "Whose bikes?" and not ChangeSet.objects.exists()
    assert turn_history(owner)[-1]["question"]["id"] == asked["question"]["id"]
    with model(space(question="And another?")) as calls:
        done = run_turn(owner, "The children's", "answer-two", answers=asked["question"]["id"])
    prompt = json.loads(calls.call_args.args[0][1]["content"])
    assert prompt["your_question"] == "Whose bikes?" and prompt["your_draft"]["key"] == "bikes"
    # A second question is not asked: the change can be undone.
    assert done["change"] and "question" not in done
    assert turn_history(owner)[0]["question"] is None


def test_a_page_request_continues_as_a_page_request(owner):
    apply(owner, [make_type()])
    page = {
        "summary": "Page",
        "reply": "Done.",
        "page_key": "home",
        "title": "Home",
        "new_types": [],
        "blocks": [{"kind": "list", "title": "Notes", "type_key": "note"}],
    }
    with model({**page, "question": "Which list?"}):
        asked = run_turn(owner, "Add a list to the homepage", "question-page", current_page_key="home")
    with model(page) as calls:
        done = run_turn(owner, "Notes", "answer-page", answers=asked["question"]["id"])
    assert "DraftBlock" in calls.call_args.args[1]["schema"]["$defs"]
    assert done["change"] and Resource.objects.filter(kind="page", key="home").exists()


def test_only_the_same_person_can_answer_and_only_for_ten_minutes(owner):
    asked = run_turn(owner, "Create a new list", "question-three")
    other = Member.objects.create(
        user=get_user_model().objects.create_user("other"), household=owner.household, role="adult"
    )
    for actor, key in ((other, "not-mine-key"), (owner, "too-late-key")):
        if actor is owner:
            HeldDraft.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        with model() as calls, pytest.raises(KernelError) as caught:
            run_turn(actor, "Our bikes", key, answers=asked["question"]["id"])
        assert caught.value.code == "question_expired" and not calls.called


def test_a_question_is_not_answered_through_another_service(owner, settings):
    asked = run_turn(owner, "Create a new list", "question-four")
    held = HeldDraft.objects.get()
    held.payload["source"] = ["cloud", "models.example"]
    held.save()
    with model(), pytest.raises(KernelError, match="no longer open"):
        run_turn(owner, "Our bikes", "answer-four", answers=asked["question"]["id"])


def test_any_other_finished_message_closes_the_question(owner):
    asked = run_turn(owner, "Create a new list", "question-five")
    reply = {"summary": "Hello", "reply": "Hello.", "operations": [], "queries": []}
    with model(reply):
        run_turn(owner, "What can you do?", "something-else")
    assert not HeldDraft.objects.exists() and asked["question"]


def test_a_failed_answer_can_be_repeated_with_the_same_key(owner):
    asked = run_turn(owner, "Create a new list", "question-six")
    with patch("household.agent.call_model", side_effect=OSError("offline")), pytest.raises(KernelError):
        run_turn(owner, "Our bikes", "answer-six", answers=asked["question"]["id"])
    assert AgentTurn.objects.get(key="answer-six").status == "failed" and HeldDraft.objects.count() == 1
    with model(space()):
        done = run_turn(owner, "Our bikes", "answer-six", answers=asked["question"]["id"])
    assert done["change"] and not HeldDraft.objects.exists()


@pytest.mark.parametrize(
    ("text", "answers_it"),
    [("Our bikes", True), ("Show the notes", False), ("Create a list of films", False)],
)
def test_in_a_chat_a_whole_command_is_a_new_request(owner, text, answers_it):
    from household.models import TelegramAccount

    account = TelegramAccount.objects.create(user=owner.user, telegram_id=7, dm_chat_id=7)
    chat = {"source": "telegram", "telegram_account_id": account.pk}
    apply(owner, [make_type()])
    run_turn(owner, "Create a new list", "question-chat", **chat)
    reply = {"summary": "Read", "reply": "Nothing yet.", "operations": [], "queries": []}
    films = space(key="films", title="Films")
    films["definition"] = {**films["definition"], "label": "Film", "plural": "Films"}
    lookup = {**reply, "queries": [{"type_key": "note"}]}
    answers = [space()] if answers_it else [lookup, reply] if "Show" in text else [films]
    with model(*answers) as calls:
        run_turn(owner, text, "answer-chat", **chat)
    prompt = json.loads(calls.call_args_list[0].args[0][1]["content"])
    assert ("Create a new list\n" in prompt["request"]) is answers_it
    assert not HeldDraft.objects.exists()


def test_a_small_model_only_settles_what_the_message_asks_for(owner, settings):
    settings.AI_SMALL_MODEL = "tiny-model"
    with model({"intent": "create", "explicit_change": False}, space()) as calls:
        assert run_turn(owner, "Somewhere for our bikes", "two-models-key")["change"]
    assert [call.args[1]["model"] for call in calls.call_args_list] == ["tiny-model", "test-model"]


def test_a_missing_small_model_does_not_stop_the_assistant(owner, settings):
    settings.AI_SMALL_MODEL = "tiny-model"

    def answer(messages, config):
        if config["model"] == "tiny-model":
            raise ValueError("not installed")
        return json.dumps(
            {"intent": "create", "explicit_change": False}
            if "Classify" in messages[0]["content"]
            else space()
        )

    with patch("household.agent.call_model", side_effect=answer):
        assert run_turn(owner, "Somewhere for our bikes", "one-model-key")["change"]
