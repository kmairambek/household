from datetime import date, datetime, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from household.kernel import execute
from household.models import Member, Notification
from household.workflows import local_today, notifications, run_due, run_for_member
from household_sdk.contracts import ChangeRequest


def seed(owner, records=1, schedule="date", **values):
    definition = {
        "label": "Remind",
        "type_key": "item",
        "days_before": 0,
        "recipients": "household",
        "schedule": schedule,
        **values,
    }
    if schedule != "weekly":
        definition["date_field"] = "due__date"
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "reminders-seed",
                "summary": "Reminder fixture",
                "operations": [
                    {
                        "op": "schema.put_type",
                        "key": "item",
                        "definition": {
                            "label": "Item",
                            "plural": "Items",
                            "title_field": "title",
                            "fields": [
                                {"key": "title", "label": "Title", "kind": "text", "required": True},
                                {"key": "due__date", "label": "Due", "kind": "date"},
                            ],
                        },
                    },
                    *[
                        {
                            "op": "records.create",
                            "key": f"row_{i}",
                            "type_key": "item",
                            "data": {"title": f"Item {i}", "due__date": "2026-09-07"},
                        }
                        for i in range(records)
                    ],
                    {"op": "workflow.put", "key": "remind", "definition": definition},
                ],
            }
        ),
    )


def test_household_midnight_and_sql_date_filter(owner):
    owner.household.timezone = "Asia/Bishkek"
    owner.household.save(update_fields=["timezone"])
    seed(owner)
    with patch(
        "household.workflows.timezone.now", return_value=datetime(2026, 9, 6, 19, tzinfo=timezone.utc)
    ):
        assert local_today(owner.household) == date(2026, 9, 7)
        assert run_for_member(owner) == 1
    notice = notifications(owner)[0]
    assert notice["due"] == "2026-09-07"
    assert notice["link"] == f"/h/{owner.household_id}/record/row_0"
    assert notice["type_key"] == "item"


def test_relative_dates_and_changed_record_recheck(owner):
    seed(owner, schedule="relative", offset_days=3)
    assert run_for_member(owner, date(2026, 9, 9)) == 0
    assert run_for_member(owner, date(2026, 9, 10)) == 1
    assert run_for_member(owner, date(2026, 9, 10)) == 0
    assert notifications(owner)[0]["due"] == "2026-09-10"
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 1,
                "idempotency_key": "shift-relative-date",
                "summary": "Shift date",
                "operations": [{"op": "records.update", "key": "row_0", "data": {"due__date": "2026-09-08"}}],
            }
        ),
    )
    assert notifications(owner) == []


def test_weekly_recurrence_repeats_next_week_and_deduplicates_same_day(owner):
    seed(owner, schedule="weekly", weekdays=[0])
    assert run_for_member(owner, date(2026, 9, 6)) == 0
    assert run_for_member(owner, date(2026, 9, 7)) == 1
    assert run_for_member(owner, date(2026, 9, 7)) == 0
    assert run_for_member(owner, date(2026, 9, 14)) == 1
    assert {item["due"] for item in notifications(owner)} == {"2026-09-07", "2026-09-14"}


def test_worker_enters_each_household_once(owner, another_home):
    for index in range(4):
        Member.objects.create(
            household=owner.household,
            user=get_user_model().objects.create_user(f"adult_{index}"),
            role="adult",
        )
    with patch("household.workflows.run_for_household", return_value=0) as runner:
        assert run_due() == 0
    assert runner.call_count == 2


def test_notification_reads_cache_types_records_and_workflows(owner):
    seed(owner, records=20)
    run_for_member(owner, date(2026, 9, 7))
    with CaptureQueriesContext(connection) as queries:
        assert len(notifications(owner)) == 20
    assert len(queries) <= 7, len(queries)


def test_reminder_hidden_date_does_not_reveal_due_to_member(owner):
    user = get_user_model().objects.create_user("reminder_member")
    member = Member.objects.create(household=owner.household, user=user, role="member")
    seed(owner)
    from household.models import Resource

    typ = Resource.objects.get(kind="type", key="item")
    typ.body["fields"][1]["read"] = "adults"
    typ.save(update_fields=["body"])
    assert run_for_member(owner, date(2026, 9, 7)) == 1
    assert not Notification.objects.filter(recipient=member).exists()


def test_worker_skips_deleted_homes_and_tolerates_deletion_race(owner, another_home):
    from django.utils import timezone as django_timezone

    from household.kernel import KernelError

    owner.household.deleted_at = django_timezone.now()
    owner.household.save(update_fields=["deleted_at"])
    with patch("household.workflows.run_for_household", return_value=0) as runner:
        assert run_due() == 0
    assert runner.call_count == 1
    assert runner.call_args.args[0].household_id == another_home.household_id
    owner.household.deleted_at = None
    owner.household.save(update_fields=["deleted_at"])
    with patch(
        "household.workflows.run_for_household",
        side_effect=[KernelError("household_deleted", "Deleted", 404), 2],
    ) as runner:
        assert run_due() == 2
    assert runner.call_count == 2
