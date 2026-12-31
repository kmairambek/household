"""One question back. The unfinished request waits ten minutes for the same person's next message."""

from datetime import timedelta

from django.utils import timezone

from .kernel import fail
from .models import AgentTurn, HeldDraft

HOLD = timedelta(minutes=10)
PURPOSE = "question"


def ask_back(actor, info, question, **unfinished):
    """Keep the request instead of guessing. Called inside the transaction that finishes the turn."""
    close(actor)
    held = HeldDraft.objects.create(
        household_id=actor.household_id,
        member=actor,
        purpose=PURPOSE,
        payload={"question": question, "source": source_of(info), **unfinished},
        expires_at=timezone.now() + HOLD,
    )
    return {"id": str(held.pk), "expires_at": held.expires_at.isoformat()}


def source_of(info):
    """What a person wrote for one service is not passed on to another."""
    return [info["provider"], info["host"]]


def answered(actor, turn, info, answers=None, newest=False):
    """The request this message answers. A repeated turn keeps the one it started with.

    `answers` is the question a person saw when they wrote. A chat without such a choice asks for the
    newest one and decides itself whether the message is an answer.
    """
    chosen = turn.result.get("_answers") or (str(answers) if answers else None)
    if not chosen and not newest:
        return None
    waiting = HeldDraft.objects.filter(
        household_id=actor.household_id, member=actor, purpose=PURPOSE, expires_at__gt=timezone.now()
    )
    held = waiting.filter(pk=chosen).first() if chosen else waiting.order_by("-created_at").first()
    if held and held.payload["source"] != source_of(info):
        held = None
    if held is None and chosen:
        fail("question_expired", "That question is no longer open. Send the whole request again", 410)
    return held


def take(actor, turn, held):
    """Tie the question to this turn and give it time for a retry or an approval."""
    turn.result = {**turn.result, "_answers": str(held.pk)}
    AgentTurn.objects.filter(pk=turn.pk, household_id=actor.household_id).update(result=turn.result)
    HeldDraft.objects.filter(pk=held.pk, household_id=actor.household_id).update(
        expires_at=timezone.now() + HOLD
    )


def close(actor):
    """Only the next message can answer. After any finished turn the question is gone."""
    HeldDraft.objects.filter(household_id=actor.household_id, member=actor, purpose=PURPOSE).delete()


def still_open(actor):
    """The question this person can answer now, for a screen that was closed in between."""
    return set(
        str(pk)
        for pk in HeldDraft.objects.filter(
            household_id=actor.household_id, member=actor, purpose=PURPOSE, expires_at__gt=timezone.now()
        ).values_list("pk", flat=True)
    )
