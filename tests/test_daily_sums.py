from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from household.kernel import KernelError, query_rows
from household_sdk.contracts import Query
from tests.test_kernel import apply, make_type, member


def test_daily_sums_follow_household_month_and_permissions_before_limit(owner):
    owner.household.timezone = "Asia/Bishkek"
    owner.household.save()
    other = member(owner, "adult")
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "when", "label": "When", "kind": "datetime"},
        {"key": "amount", "label": "Amount", "kind": "money"},
    ]
    apply(owner, [make_type(fields=fields)])
    apply(
        owner,
        [
            {
                "op": "records.create",
                "key": key,
                "type_key": "note",
                "visibility": visibility,
                "data": {"title": key, "when": when, "amount": amount},
            }
            for key, when, amount, visibility in [
                ("first", "2026-08-31T19:00:00+00:00", "10.10", "household"),
                ("second", "2026-09-01T02:00:00+00:00", "20.20", "household"),
                ("private", "2026-09-01T02:00:00+00:00", "999.00", "private"),
                ("next_month", "2026-09-30T19:00:00+00:00", "888.00", "household"),
            ]
        ],
    )
    query = Query(
        type_key="note",
        period={"kind": "this_month", "field": "when"},
        aggregate="sum",
        aggregate_field="amount",
        group_by={"field": "when", "bucket": "day"},
        limit=1,
    )
    with patch("household.queries.timezone.now", return_value=datetime(2026, 9, 11, tzinfo=timezone.utc)):
        result = query_rows(other, query)
    assert result["value"] == "30.30" and result["total"] == 2
    assert len(result["rows"]) == 1 and result["truncated"]
    assert len(result["series"]) == 30
    assert result["series"][0] == {"date": "2026-09-01", "value": "30.30", "count": 2}
    assert result["series"][1]["value"] == "0"


def test_period_cannot_filter_on_a_private_field(owner):
    apply(
        owner,
        [
            make_type(
                fields=[
                    {"key": "title", "label": "Title", "kind": "text", "required": True},
                    {"key": "when", "label": "When", "kind": "date", "read": "private"},
                ]
            )
        ],
    )
    with pytest.raises(KernelError, match="unavailable field"):
        query_rows(owner, Query(type_key="note", period={"kind": "this_month", "field": "when"}))
