"""Synthetic dashboard fixtures shared by compiler tests and live evaluation."""

import json
from pathlib import Path

ROOT = Path(__file__).parent
CASES = [json.loads(line) for line in (ROOT / "dashboards.jsonl").read_text().splitlines()]
TYPES = json.loads((ROOT / "dashboard_types.json").read_text())


def seed_operations(case):
    return [
        {
            "op": "schema.put_type",
            "key": typ["key"],
            "definition": {
                **{k: v for k, v in typ.items() if k != "key"},
                "policy": {"read": "household", "write": "adults"},
            },
        }
        for typ in TYPES
        if typ["key"] in case["types"]
    ] + [
        {
            "op": "ui.put_page",
            "key": "budget",
            "definition": {
                "title": "Budget",
                "components": [{"key": "intro", "kind": "text", "title": "Budget", "text": "Family budget"}],
                "policy": {"read": "adults", "write": "adults"},
            },
        }
    ]


def assert_shape(case, resources):
    expected = case["expected"]
    pages = [r for r in resources if r["kind"] == "page" and r["key"] == expected.get("page", "home")]
    assert pages, "Missing requested page"
    components = pages[0]["body"]["components"]
    queries = [
        r["body"]
        for r in resources
        if r["kind"] == "query" and any(c.get("query_key") == r["key"] for c in components)
    ]
    assert queries, "No data queries saved"
    requested_filters = [p for b in case["draft"]["blocks"] for p in b.get("filters", [])]
    actual_filters = [p for q in queries for p in q["where"]]
    assert all(p in actual_filters for p in requested_filters), "Missing requested filter/value"
    assert all(p in requested_filters for p in actual_filters), "Invented filter"
    if "new_types" in expected:
        assert (
            len([r for r in resources if r["kind"] == "type" and r["key"] not in case["types"]])
            == expected["new_types"]
        ), "Wrong new type count"
    if "queries" in expected:
        assert len(queries) == expected["queries"], "Wrong query count"
    for kind in expected.get("kinds", []):
        assert any(c["kind"] == kind or kind == "list" and c["kind"] == "table" for c in components), (
            f"Missing {kind}"
        )
    for key in ("aggregate", "descending", "limit"):
        if key in expected:
            assert any(q.get(key) == expected[key] for q in queries), f"Missing {key}"
    for key, container, field in [
        ("period", "period", "kind"),
        ("bucket", "group_by", "bucket"),
        ("group", "group_by", "field"),
        ("top", "group_by", "top"),
        ("others", "group_by", "others"),
    ]:
        if key in expected:
            assert any((q.get(container) or {}).get(field) == expected[key] for q in queries), (
                f"Missing {key}"
            )
    for key, field in [("filter_field", "field"), ("filter_op", "op")]:
        if key in expected:
            assert any(p[field] == expected[key] for q in queries for p in q["where"]), f"Missing {key}"
    if expected.get("compare"):
        assert any(q.get("compare") == "previous_period" for q in queries), "Missing comparison"
    if "mark" in expected:
        assert any((c.get("chart") or {}).get("type") == expected["mark"] for c in components), (
            "Wrong chart mark"
        )
    if "target" in expected:
        assert any(str((c.get("chart") or {}).get("target")) == expected["target"] for c in components), (
            "Wrong target"
        )
    if expected.get("rail"):
        assert any(
            c.get("rail") and sum(b.get("rail") == c["rail"] for b in components) >= 2 for c in components
        ), "Missing swipe rail"
