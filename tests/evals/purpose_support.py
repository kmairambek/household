"""Can the assistant set up a purpose nobody prepared, and leave questions alone?"""

import json
from collections import Counter
from pathlib import Path


def load(name):
    return [json.loads(line) for line in Path(__file__).with_name(name).read_text().splitlines() if line]


CASES = load("purposes.jsonl")
# Never use these to tune prompts or word lists: they show whether a change works in general.
UNSEEN = load("purposes_unseen.jsonl")


def seed_operations(case):
    if not case.get("seed"):
        return []
    fields = [("title", "Title", "text"), ("year", "Year", "number"), ("seen_on", "Seen on", "date")]
    return [
        {
            "op": "schema.put_type",
            "key": "film",
            "definition": {
                "label": "Film",
                "plural": "Films",
                "title_field": "title",
                "fields": [{"key": key, "label": label, "kind": kind} for key, label, kind in fields],
            },
        }
    ]


def assert_shape(case, resources):
    types = [r for r in resources if r["kind"] == "type" and r["key"] != "film"]
    assert len(types) == 1, f"Expected one new collection, got {len(types)}"
    kinds = Counter(field["kind"] for field in types[0]["body"]["fields"])
    # What the cases call text may have a kind of its own by now.
    kinds["text"] += kinds["member"] + kinds["tags"] + kinds["link"]
    missing = Counter(case["kinds"]) - kinds
    assert not missing, f"Missing field kinds: {dict(missing)}; got {dict(kinds)}"
    components = [c for r in resources if r["kind"] == "page" for c in r["body"]["components"]]
    shown = {c["kind"] for c in components if c.get("type_key") == types[0]["key"]}
    assert shown - {"form"}, "No page shows the collection"
    assert "form" in shown, "No form adds to the collection"
