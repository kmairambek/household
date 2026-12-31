"""Reminders that come back every so many hours, days, weeks, months or years."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from test_kernel import apply, make_type, member, record

from household.kernel import KernelError, undo
from household.models import Notification, Resource
from household.repeats import turn
from household.workflows import finish, notifications, run_for_household
from household_sdk.contracts import Repeat, UndoRequest, WorkflowDef

PARIS = ZoneInfo("Europe/Paris")


def every(count, unit, **values):
    return Repeat(count=count, unit=unit, **values).model_dump()


def at(text, zone=PARIS):
    return datetime.fromisoformat(text).replace(tzinfo=zone)


@pytest.mark.parametrize(
    ("value", "rule", "now", "due"),
    [
        # Three days after it was last done, then every three days until somebody does it.
        ("2026-01-01", every(3, "day"), "2026-01-03 23:59", None),
        ("2026-01-01", every(3, "day"), "2026-01-04 00:00", "2026-01-04"),
        ("2026-01-01", every(3, "day"), "2026-01-20 12:00", "2026-01-19"),
        ("2026-01-01", every(2, "week"), "2026-01-15 00:00", "2026-01-15"),
        # The end of the month stays the end of the month, and comes back to the 31st.
        ("2026-01-31", every(1, "month"), "2026-02-28 08:00", "2026-02-28"),
        ("2026-01-31", every(1, "month"), "2026-03-30 08:00", "2026-02-28"),
        ("2026-01-31", every(1, "month"), "2026-03-31 08:00", "2026-03-31"),
        ("2024-02-29", every(1, "year"), "2027-03-01 08:00", "2027-02-28"),
        ("2024-02-29", every(4, "year"), "2028-02-29 08:00", "2028-02-29"),
        # A date that says when it is due next is itself the first turn.
        ("2026-01-05", every(1, "month", date_means="next"), "2026-01-04 23:00", None),
        ("2026-01-05", every(1, "month", date_means="next"), "2026-01-05 00:00", "2026-01-05"),
        ("2026-01-05", every(1, "month", date_means="next"), "2026-03-01 00:00", "2026-02-05"),
        # A time of day is a time on the family's clock, also after the clocks change on 29 March.
        ("2026-03-28", every(1, "day", time="08:00"), "2026-03-29 07:59", None),
        ("2026-03-28", every(1, "day", time="08:00"), "2026-03-29 08:00", "2026-03-29T08:00+02:00"),
        ("2026-03-27T08:00:00+01:00", every(1, "day"), "2026-03-30 08:00", "2026-03-30T08:00+02:00"),
        # Eight hours are eight real hours, also in that night.
        ("2026-03-28T22:00:00+01:00", every(8, "hour"), "2026-03-29 07:00", "2026-03-29T07:00+02:00"),
        ("2026-03-28T22:00:00+01:00", every(8, "hour"), "2026-03-29 06:59", None),
        # Someone wrote a date that has not come yet, or one no calendar reaches.
        ("2026-05-01", every(3, "day"), "2026-01-01 00:00", None),
        ("9999-12-31", every(1, "year"), "2026-01-01 00:00", None),
    ],
)
def test_when_a_turn_is_due(value, rule, now, due):
    assert turn(value, rule, PARIS, at(now)) == due


def test_the_end_is_the_last_day_and_the_turn_before_it_still_counts():
    rule = every(3, "day")
    assert turn("2026-01-01", rule, PARIS, at("2026-01-10 09:00"), end="2026-01-10") == "2026-01-10"
    assert turn("2026-01-01", rule, PARIS, at("2026-02-10 09:00"), end="2026-01-09") == "2026-01-07"
    assert turn("2026-01-01", rule, PARIS, at("2026-01-07 09:00"), skip=1, end="2026-01-09") is None


@pytest.mark.parametrize(
    "values",
    [
        {"schedule": "every"},
        {"schedule": "date", "every": {"unit": "day"}},
        {"schedule": "every", "every": {"unit": "day"}, "date_field": None},
        {"schedule": "every", "every": {"unit": "day", "count": 0}},
        {"schedule": "every", "every": {"unit": "hour", "time": "08:00"}},
        {"schedule": "every", "every": {"unit": "day", "time": "24:00"}},
        {"schedule": "every", "every": {"unit": "day", "count": 3}, "days_before": 3},
        {"schedule": "every", "every": {"unit": "hour", "count": 8}, "days_before": 1},
        {"schedule": "every", "every": {"unit": "week", "entries": "newest", "date_means": "next"}},
        {"schedule": "every", "every": {"unit": "week", "entries": "newest", "until_field": "end"}},
    ],
)
def test_a_rule_that_makes_no_sense_is_refused(values):
    with pytest.raises(ValidationError):
        WorkflowDef.model_validate({"label": "Rule", "type_key": "item", "date_field": "on", **values})


def test_older_rules_stay_valid_and_a_repeating_one_gives_no_notice_unless_asked():
    old = {"label": "Rule", "type_key": "item", "date_field": "on"}
    assert WorkflowDef.model_validate(old).days_before == 30
    assert WorkflowDef.model_validate({**old, "schedule": "every", "every": {"unit": "day"}}).days_before == 0


FIELDS = [
    {"key": "title", "label": "Title", "kind": "text", "required": True},
    {"key": "last", "label": "Last", "kind": "date"},
    {"key": "taken", "label": "Taken", "kind": "datetime"},
    {"key": "until", "label": "Until", "kind": "date"},
]


def rule(owner, repeat, field="last", **values):
    definition = {
        "label": "Water",
        "type_key": "item",
        "date_field": field,
        "schedule": "every",
        "every": repeat,
        "recipients": "household",
        **values,
    }
    return apply(owner, [{"op": "workflow.put", "key": "water", "definition": definition}])


def start(owner, rows, repeat, field="last", policy=None, **values):
    kind = make_type()
    kind["definition"]["fields"] = FIELDS
    if policy:
        kind["definition"]["policy"] = policy
    entries = [
        {"op": "records.create", "key": key, "type_key": kind["key"], "data": {"title": key, **data}}
        for key, data in rows.items()
    ]
    apply(owner, [kind, *entries])
    rule(owner, repeat, field, type_key=kind["key"], **values)


def told(actor):
    return [(item["title"], item["due"], item["action"]) for item in notifications(actor)]


def test_a_reminder_comes_back_until_it_is_done(owner):
    start(owner, {"fern": {"last": "2026-01-01"}, "cactus": {}}, {"count": 3, "unit": "day"})
    assert run_for_household(owner, now=at("2026-01-03 12:00", UTC)) == 0
    assert run_for_household(owner, now=at("2026-01-04 12:00", UTC)) == 1
    assert run_for_household(owner, now=at("2026-01-05 12:00", UTC)) == 0
    # The server was off for two weeks: one reminder, not five.
    assert run_for_household(owner, now=at("2026-01-20 12:00", UTC)) == 1
    assert told(owner) == [("fern", "2026-01-19", "done")]
    assert Notification.objects.filter(read=False).count() == 1

    note = notifications(owner)[0]["id"]
    with patch("household.workflows.timezone.now", return_value=at("2026-01-20 13:00", UTC)):
        done = finish(owner, note, "Done")
    assert done["next"] == "2026-01-23" and done["title"] == "fern"
    assert Resource.objects.get(key="fern").body["data"]["last"] == "2026-01-20"
    assert notifications(owner) == []
    with pytest.raises(KernelError, match="already done"):
        finish(owner, note, "Done")

    # Taking it back brings the reminder back, and it can be done again.
    owner.household.refresh_from_db()
    undo(
        owner,
        done["change"]["id"],
        UndoRequest(expected_version=owner.household.version, idempotency_key="take-it-back"),
    )
    assert told(owner) == [("fern", "2026-01-19", "done")]
    assert finish(owner, note, "Done")["change"]["id"] != done["change"]["id"]


def test_a_next_date_moves_past_missed_turns_and_notice_comes_early(owner):
    repeat = {"count": 1, "unit": "month", "date_means": "next"}
    start(owner, {"rent": {"last": "2026-01-05"}}, repeat, days_before=3)
    assert run_for_household(owner, now=at("2026-01-01 12:00", UTC)) == 0
    assert run_for_household(owner, now=at("2026-01-02 12:00", UTC)) == 1
    note = notifications(owner)[0]["id"]
    with patch("household.workflows.timezone.now", return_value=at("2026-01-03 13:00", UTC)):
        assert finish(owner, note, "Paid")["next"] == "2026-02-05"
    assert run_for_household(owner, now=at("2026-01-04 12:00", UTC)) == 0
    assert run_for_household(owner, now=at("2026-04-20 12:00", UTC)) == 1
    assert told(owner) == [("rent", "2026-04-05", "done")]
    with patch("household.workflows.timezone.now", return_value=at("2026-04-20 13:00", UTC)):
        assert finish(owner, notifications(owner)[0]["id"], "Paid")["next"] == "2026-05-05"


def test_hours_count_from_the_moment_it_was_done_and_stop_at_the_end(owner):
    rows = {
        "pills": {"taken": "2026-01-01T06:00:00+00:00", "until": "2026-01-02"},
        "old": {"taken": "2025-01-01T06:00:00+00:00", "until": "2025-01-05"},
    }
    start(owner, rows, {"count": 8, "unit": "hour", "until_field": "until"}, field="taken")
    assert run_for_household(owner, now=at("2026-01-01 13:59", UTC)) == 0
    assert run_for_household(owner, now=at("2026-01-01 14:00", UTC)) == 1
    assert told(owner) == [("pills", "2026-01-01T14:00+00:00", "done")]
    with patch("household.workflows.timezone.now", return_value=at("2026-01-01 14:30", UTC)):
        assert finish(owner, notifications(owner)[0]["id"], "Taken")["next"] == "2026-01-01T22:30+00:00"
    assert Resource.objects.get(key="pills").body["data"]["taken"] == "2026-01-01T14:30+00:00"
    assert run_for_household(owner, now=at("2026-01-02 23:00", UTC)) == 1
    assert run_for_household(owner, now=at("2026-01-03 09:00", UTC)) == 0
    with patch("household.workflows.timezone.now", return_value=at("2026-01-02 23:30", UTC)):
        assert finish(owner, notifications(owner)[0]["id"], "Taken")["next"] is None


def test_in_a_diary_only_the_newest_entry_counts(owner):
    rows = {f"day_{n}": {"last": f"2026-01-0{n}"} for n in range(1, 6)}
    start(owner, rows, {"count": 1, "unit": "week", "entries": "newest"})
    assert run_for_household(owner, now=at("2026-01-11 12:00", UTC)) == 0
    assert run_for_household(owner, now=at("2026-01-12 12:00", UTC)) == 1
    assert told(owner) == [("Water", "2026-01-12", "add")]
    with pytest.raises(KernelError) as error:
        finish(owner, notifications(owner)[0]["id"], "Done")
    assert error.value.code == "forbidden"
    # Writing something new is what moves it on.
    apply(owner, [record("day_12") | {"data": {"title": "day_12", "last": "2026-01-12"}}])
    assert notifications(owner) == []
    assert run_for_household(owner, now=at("2026-01-18 12:00", UTC)) == 0


def test_only_people_who_may_change_the_entry_can_say_it_is_done(owner):
    adults_write = {"read": "household", "write": "adults"}
    start(owner, {"fern": {"last": "2026-01-01"}}, {"count": 3, "unit": "day"}, policy=adults_write)
    viewer, child = member(owner, "viewer"), member(owner)
    run_for_household(owner, now=at("2026-01-04 12:00", UTC))
    assert told(viewer) == told(child) == [("fern", "2026-01-04", None)]
    for person in (viewer, child):
        with pytest.raises(KernelError) as error:
            finish(person, notifications(person)[0]["id"], "Done")
        assert error.value.code == "forbidden"
    with pytest.raises(KernelError) as error:
        finish(owner, notifications(child)[0]["id"], "Done")
    assert error.value.code == "not_found"


def test_one_person_doing_it_clears_it_for_everyone(owner):
    start(
        owner,
        {"fern": {"last": "2026-01-01"}},
        {"count": 3, "unit": "day"},
    )
    child = member(owner)
    assert run_for_household(owner, now=at("2026-01-04 12:00", UTC)) == 2
    finish(child, notifications(child)[0]["id"], "Done")
    assert notifications(owner) == notifications(child) == []


@pytest.mark.parametrize(
    ("repeat", "field", "code"),
    [
        ({"unit": "hour"}, "last", "workflow_time"),
        ({"unit": "day"}, "title", "invalid_workflow"),
        ({"unit": "day", "until_field": "taken"}, "last", "invalid_workflow"),
        ({"unit": "day", "until_field": "gone"}, "last", "invalid_workflow"),
    ],
)
def test_a_rule_needs_the_right_kind_of_date(owner, repeat, field, code):
    with pytest.raises(KernelError) as error:
        start(owner, {}, repeat, field=field)
    assert error.value.code == code


def test_a_new_rule_over_many_entries_asks_few_questions(owner, django_assert_max_num_queries):
    rows = {f"plant_{n}": {"last": "2026-01-01"} for n in range(30)}
    start(owner, rows, {"count": 3, "unit": "day"})
    now = at("2026-01-04 12:00", UTC)
    assert run_for_household(owner, now=now) == 30
    # Every minute after that costs the same few questions, however many entries there are.
    with django_assert_max_num_queries(12):
        assert run_for_household(owner, now=now + timedelta(minutes=1)) == 0
