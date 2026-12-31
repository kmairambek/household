"""Does the assistant turn a spoken wish into the reminder that was meant?"""

from tests.evals.purpose_support import load

CASES = load("reminders.jsonl")
COLLECTIONS = {
    "plant": ("Plant", "Plants", [("watered", "Watered", "date"), ("room", "Room", "text")]),
    "bill": ("Bill", "Bills", [("amount", "Amount", "money"), ("due", "Due", "date")]),
    "person": ("Person", "People", [("born", "Born", "date")]),
    "pet": ("Pet", "Pets", [("kind", "Kind", "text")]),
}


def seed_operations(case):
    title = {"key": "title", "label": "Name", "kind": "text", "required": True}
    return [
        {
            "op": "schema.put_type",
            "key": key,
            "definition": {
                "label": label,
                "plural": plural,
                "title_field": "title",
                "fields": [title, *({"key": k, "label": name, "kind": kind} for k, name, kind in fields)],
            },
        }
        for key, (label, plural, fields) in COLLECTIONS.items()
    ]


def assert_shape(case, resources):
    rules = [r["body"] for r in resources if r["kind"] == "workflow"]
    assert len(rules) == 1, f"Expected one reminder, got {len(rules)}"
    said = {**rules[0], **(rules[0]["every"] or {})}
    wrong = {key: said.get(key) for key, value in case["rule"].items() if said.get(key) != value}
    assert not wrong, f"Differs: {wrong}"
    if "adds" in case:
        fields = next(r for r in resources if r["key"] == rules[0]["type_key"])["body"]["fields"]
        kind = next(f["kind"] for f in fields if f["key"] == rules[0]["date_field"])
        assert kind == case["adds"], f"Counts from a {kind}"
