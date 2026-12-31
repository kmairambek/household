from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from household.kernel import KernelError, describe, query_rows, undo
from household.models import Resource
from household.page_drafts import PageDraft
from household.queries import period_bounds, previous_bounds
from household_sdk.contracts import Component, PageDef, Query, UndoRequest
from tests.evals.dashboard_support import CASES, assert_shape, seed_operations
from tests.test_kernel import apply, make_type, member


@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["id"]))
def test_correct_draft_compiles_applies_and_undoes_atomically(owner, case):
    apply(owner, seed_operations(case))
    before = describe(owner)
    plan = PageDraft.model_validate(case["draft"]).to_plan(before)
    receipt = apply(owner, plan["operations"])
    after = describe(owner)
    assert_shape(case, after["resources"])
    for resource in after["resources"]:
        if resource["kind"] == "query":
            query_rows(owner, Query.model_validate(resource["body"]))
    undo(
        owner,
        receipt["id"],
        UndoRequest(expected_version=receipt["version"], idempotency_key="undo-dashboard"),
    )
    restored = describe(owner)
    assert [(r["kind"], r["key"], r["body"]) for r in restored["resources"]] == [
        (r["kind"], r["key"], r["body"]) for r in before["resources"]
    ]


@pytest.mark.parametrize(
    "kind,start,end",
    [
        ("this_week", "2024-02-26", "2024-03-04"),
        ("last_week", "2024-02-19", "2024-02-26"),
        ("this_month", "2024-02-01", "2024-03-01"),
        ("last_month", "2024-01-01", "2024-02-01"),
        ("last_7_days", "2024-02-23", "2024-03-01"),
        ("last_30_days", "2024-01-31", "2024-03-01"),
        ("last_90_days", "2023-12-02", "2024-03-01"),
        ("this_year", "2024-01-01", "2025-01-01"),
        ("last_12_months", "2023-03-01", "2024-03-01"),
    ],
)
def test_period_boundaries_including_leap_year(kind, start, end):
    assert period_bounds(kind, date(2024, 2, 29)) == (date.fromisoformat(start), date.fromisoformat(end))
    if kind == "this_month":
        assert previous_bounds(kind, date.fromisoformat(start), date.fromisoformat(end)) == (
            date(2024, 1, 1),
            date(2024, 2, 1),
        )


def fixture(owner):
    apply(owner, seed_operations(CASES[0]))
    apply(
        owner,
        [
            dict(
                op="records.create",
                key=f"item_{i}",
                type_key="expense",
                visibility=visibility,
                data=dict(title=f"Item {i}", amount=amount, date=day, category=category),
            )
            for i, (amount, day, category, visibility) in enumerate(
                [
                    ("10", "2026-09-01", "food", "household"),
                    ("20", "2026-09-02", "food", "household"),
                    ("5", "2026-09-03", "home", "household"),
                    ("1", "2026-09-04", "transport", "household"),
                    ("3", "2026-09-05", "transport", "household"),
                    ("100", "2026-08-05", "food", "household"),
                    ("999", "2026-09-04", "food", "private"),
                    ("888", "2026-08-05", "food", "private"),
                ]
            )
        ],
    )


@pytest.mark.parametrize(
    "aggregate,value,other",
    [("sum", "39", "9"), ("avg", "7.8", "3"), ("min", "1", "1"), ("max", "20", "5"), ("count", 5, 3)],
)
def test_grouping_weighted_other_comparison_and_limit_are_viewer_scoped(owner, aggregate, value, other):
    fixture(owner)
    adult = member(owner, "adult")
    q = Query(
        type_key="expense",
        aggregate=aggregate,
        aggregate_field=None if aggregate == "count" else "amount",
        period={"kind": "this_month", "field": "date"},
        group_by={"field": "category", "top": 1},
        compare="previous_period",
        limit=1,
    )
    with patch("household.queries.timezone.now", return_value=datetime(2026, 9, 11, tzinfo=timezone.utc)):
        result = query_rows(adult, q)
    assert str(result["value"]) == str(value)
    assert result["total"] == 5 and len(result["rows"]) == 1 and result["truncated"]
    assert result["groups"][-1]["key"] == "__other__"
    if aggregate != "count":
        assert Decimal(result["groups"][-1]["value"]) == Decimal(other)
    assert str(result["previous_value"]) == ("1" if aggregate == "count" else "100")


def test_predicates_and_empty_values(owner):
    fixture(owner)
    q = Query(
        type_key="expense",
        where=[{"field": "category", "op": "in", "value": ["home", "transport"]}],
        aggregate="count",
    )
    assert query_rows(owner, q)["value"] == 3
    assert (
        query_rows(
            owner, Query(type_key="expense", where=[{"field": "paid", "op": "is_empty", "value": True}])
        )["total"]
        == 8
    )
    with pytest.raises(ValidationError):
        Query(type_key="expense", where=[{"field": "title", "op": "in", "value": ["a"] * 21}])


@pytest.mark.parametrize("use", ["group", "compare", "filter"])
def test_private_fields_cannot_leak_through_dashboard_queries(owner, use):
    apply(
        owner,
        [
            make_type(
                fields=[
                    {"key": "title", "label": "Title", "kind": "text", "required": True},
                    {"key": "secret", "label": "Secret", "kind": "date", "read": "private"},
                ]
            )
        ],
    )
    extra = (
        {"group_by": {"field": "secret", "bucket": "month"}}
        if use == "group"
        else {"period": {"field": "secret", "kind": "this_month"}, "compare": "previous_period"}
        if use == "compare"
        else {"where": [{"field": "secret", "op": "is_empty", "value": False}]}
    )
    with pytest.raises(KernelError, match="unavailable field"):
        query_rows(owner, Query(type_key="note", aggregate="count", **extra))


def test_sealed_group_field_is_rejected_for_cloud(owner):
    apply(
        owner,
        [
            make_type(
                fields=[{"key": "title", "label": "Title", "kind": "text", "required": True, "sealed": True}]
            )
        ],
    )
    with pytest.raises(KernelError, match="sealed field"):
        query_rows(owner, Query(type_key="note", aggregate="count", group_by={"field": "title"}), cloud=True)


def test_legacy_query_normalizes_without_rewriting_resource(owner):
    apply(owner, seed_operations(CASES[0]))
    legacy = {
        "type_key": "expense",
        "period": "current_month",
        "date_field": "date",
        "group_by_day": True,
        "aggregate": "sum",
        "aggregate_field": "amount",
    }
    apply(
        owner,
        [
            {"op": "query.save", "key": "legacy", "definition": legacy},
            {
                "op": "ui.put_page",
                "key": "home",
                "definition": {
                    "title": "Legacy",
                    "components": [
                        {"key": "daily", "kind": "daily_totals", "title": "Days", "query_key": "legacy"}
                    ],
                },
            },
        ],
    )
    Resource.objects.filter(household=owner.household, kind="query", key="legacy").update(body=legacy)
    state = describe(owner)
    assert (
        next(r for r in state["resources"] if r["key"] == "legacy")["body"]["period"]["kind"] == "this_month"
    )
    assert Resource.objects.get(household=owner.household, kind="query", key="legacy").body == legacy
    query_rows(owner, Query.model_validate(legacy))


@pytest.mark.parametrize(
    "component",
    [
        {"kind": "chart", "chart": {"type": "progress", "target": 0}, "query_key": "q"},
        {"kind": "chart", "chart": {"type": "bar", "target": 100}, "query_key": "q"},
        {"kind": "metric", "chart": {"type": "bar"}},
        {"kind": "list", "type_key": "expense", "fields": ["title", "date", "amount"]},
    ],
)
def test_invalid_component_contract(component):
    with pytest.raises(ValidationError):
        Component(key="test", title="Test", **component)


def test_single_block_cannot_claim_a_swipe_rail():
    with pytest.raises(ValidationError):
        PageDef(title="Page", components=[Component(key="test", kind="text", title="Test", rail="solo")])


def test_chart_query_semantics_roll_back_all_operations(owner):
    apply(owner, seed_operations(CASES[0]))
    with pytest.raises(KernelError):
        apply(
            owner,
            [
                {
                    "op": "query.save",
                    "key": "invalid_chart",
                    "definition": {"type_key": "expense", "aggregate": "count"},
                },
                {
                    "op": "ui.put_page",
                    "key": "home",
                    "definition": {
                        "title": "Bad",
                        "components": [
                            {
                                "key": "chart",
                                "kind": "chart",
                                "title": "Chart",
                                "query_key": "invalid_chart",
                                "chart": {"type": "bar"},
                            }
                        ],
                    },
                },
            ],
        )
    assert not Resource.objects.filter(key="invalid_chart").exists()


def test_group_compare_keep_visible_record_budget(owner):
    apply(owner, seed_operations(CASES[0]))
    Resource.objects.bulk_create(
        [
            Resource(
                household=owner.household,
                owner=owner,
                kind="record",
                key=f"budget_{i}",
                body={
                    "type_key": "expense",
                    "visibility": "household",
                    "data": {
                        "title": "Budget fixture",
                        "date": "2026-09-01",
                        "amount": "1",
                        "category": "food",
                    },
                },
            )
            for i in range(2001)
        ]
    )
    with pytest.raises(KernelError, match="2,000"):
        query_rows(
            owner,
            Query(
                type_key="expense",
                aggregate="sum",
                aggregate_field="amount",
                group_by={"field": "category"},
                period={"kind": "this_month", "field": "date"},
                compare="previous_period",
            ),
        )


def test_long_telegram_replies_are_lossless_including_emoji():
    from household.telegram_bot import reply_chunks

    text = ("Complete sentence. 🏠\n" * 200) + "Last sentence and limitation."
    chunks = list(reply_chunks(text))
    assert "".join(chunks) == text
    assert all(len(c.encode("utf-16-le")) // 2 < 4000 for c in chunks)


def test_schema_matches_checked_in_contract():
    import json
    from pathlib import Path

    from household_sdk.contracts import ChangeRequest

    assert (
        json.loads(Path("contracts/household.v1.schema.json").read_text())
        == ChangeRequest.model_json_schema()
    )


@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["id"]))
def test_dashboard_commands_never_route_to_record_creation(case):
    from household.planning import intent_for, page_draft_request

    context = {"resources": [{"kind": "type", "key": key} for key in case["types"]]}
    intent = intent_for(case["request"], context, case["locale"])
    assert intent in ("build", "unknown")  # Natural word order may need the classifier.
    intent = "build"
    assert page_draft_request(case["request"], context, intent, case["locale"])


def test_draft_null_references_and_layout_hints_do_not_invent_queries(owner):
    apply(owner, seed_operations(CASES[0]))
    draft = PageDraft(
        summary="Compare",
        page_key="home",
        title="Home",
        blocks=[
            {
                "kind": "metric",
                "title": "Total",
                "type_key": "expense",
                "period": "this_month",
                "compare": True,
                "group_by": "null",
                "rail": "total",
            },
            {
                "kind": "chart",
                "title": "Daily",
                "type_key": "expense",
                "period": "this_month",
                "group_by": "date",
                "rail": "daily",
            },
        ],
    )
    plan = draft.to_plan(describe(owner))
    assert len(plan["operations"]) == 3
    components = plan["operations"][-1]["definition"]["components"]
    assert components[0]["kind"] == "metric" and components[0]["compare"]
    assert components[0]["rail"] == components[1]["rail"]
    apply(owner, plan["operations"])


def compiled(owner, **block):
    """The one block a draft becomes, with its query, after it was really saved."""
    apply(owner, seed_operations(CASES[0]))
    draft = PageDraft(
        summary="One",
        page_key="home",
        title="Home",
        blocks=[{"title": "One", "type_key": "expense", **block}],
    )
    plan = draft.to_plan(describe(owner))
    apply(owner, plan["operations"])
    page = plan["operations"][-1]["definition"]["components"][0]
    query = next(op["definition"] for op in plan["operations"] if op["op"] == "query.save")
    return page, query


def test_a_list_never_shows_totals_instead_of_entries(owner):
    page, query = compiled(owner, kind="list", aggregate="sum", group_by="category", period="this_month")
    assert page["kind"] == "list" and query["aggregate"] is None and query["group_by"] is None


def test_a_table_of_totals_for_each_group_becomes_a_chart(owner):
    page, query = compiled(owner, kind="table", aggregate="count", group_by="category", chart_type="null")
    assert (page["kind"], page["chart"]["type"]) == ("chart", "bar")
    assert query["group_by"]["field"] == "category"


@pytest.mark.parametrize(
    ("mark", "target", "kind", "chart", "grouped"),
    [
        ("progress", "500", "chart", "progress", False),
        ("bar", "2", "chart", "bar", True),
        ("bar", "0", "chart", "bar", True),
        ("progress", "null", "chart", "bar", True),
    ],
)
def test_a_goal_and_groups_are_not_mixed(owner, mark, target, kind, chart, grouped):
    page, query = compiled(owner, kind="metric", group_by="category", chart_type=mark, target=target)
    assert (page["kind"], page["chart"]["type"]) == (kind, chart)
    assert bool(query["group_by"]) is grouped


def test_a_metric_without_a_goal_stays_a_metric(owner):
    page, query = compiled(owner, kind="chart", chart_type="progress", target="0", period="last_week")
    assert page["kind"] == "metric" and query["aggregate"] == "sum"


def test_values_written_as_text_fit_the_field(owner):
    apply(owner, seed_operations({"types": ["payment"]}))
    draft = PageDraft(
        summary="Unpaid",
        page_key="home",
        title="Home",
        blocks=[
            {
                "kind": "metric",
                "title": "Unpaid",
                "type_key": "payment",
                "filters": [{"field": "paid", "op": "eq", "value": "false"}],
            }
        ],
    )
    plan = draft.to_plan(describe(owner))
    apply(owner, plan["operations"])
    query = next(op["definition"] for op in plan["operations"] if op["op"] == "query.save")
    assert query["where"][0]["value"] is False


def test_a_time_span_written_as_a_condition_is_the_period(owner):
    named = {"field": "date", "op": "in", "value": ["last_month"]}
    _, query = compiled(owner, kind="metric", filters=[named])
    assert query["period"]["kind"] == "last_month" and query["where"] == []


def test_conditions_that_exclude_the_named_time_span_do_not_empty_a_block(owner):
    long_ago = [
        {"field": "date", "op": "gte", "value": "2023-10-01"},
        {"field": "date", "op": "lt", "value": "2023-10-08"},
    ]
    _, query = compiled(owner, kind="metric", period="last_week", filters=long_ago)
    assert query["period"]["kind"] == "last_week" and query["where"] == []


@pytest.mark.parametrize(
    ("block", "period", "conditions"),
    [
        ({"kind": "chart", "period": "last_30_days", "filters": ["is_empty", True]}, "last_30_days", 0),
        ({"kind": "list", "period": "last_month", "filters": ["is_empty", True]}, None, 1),
        ({"kind": "metric", "period": "this_year", "filters": ["gte", "2023-10-01"]}, "this_year", 1),
        ({"kind": "metric", "period": "this_year", "filters": ["is_empty", False]}, "this_year", 1),
        ({"kind": "metric", "period": "all_time", "filters": ["lt", "2023-10-01"]}, "all_time", 1),
    ],
)
def test_only_a_contradiction_is_settled(owner, block, period, conditions):
    op, value = block["filters"]
    _, query = compiled(owner, **{**block, "filters": [{"field": "date", "op": op, "value": value}]})
    assert (query["period"] or {}).get("kind") == period and len(query["where"]) == conditions
