"""Does the assistant use people, linked entries, tags, web addresses, limits and files as meant?"""

from collections import Counter

from tests.evals.purpose_support import load

CASES = load("fields.jsonl")
PEOPLE = ("Robin", "Mira")
TITLE = {"key": "title", "label": "Title", "kind": "text", "required": True}


def collection(key, label, plural, *fields):
    definition = {"label": label, "plural": plural, "title_field": "title", "fields": [TITLE, *fields]}
    return {"op": "schema.put_type", "key": key, "definition": definition}


def seed_operations(case, people):
    """Two unrelated collections. Cases that start something new begin with an empty household."""
    if "kinds" in case:
        return []
    return [
        collection(
            "chore",
            "Chore",
            "Chores",
            {"key": "turn", "label": "Whose turn", "kind": "member"},
            {"key": "due", "label": "Due", "kind": "date"},
        ),
        collection("album", "Album", "Albums"),
        collection(
            "clip",
            "Clip",
            "Clips",
            {"key": "album", "label": "Album", "kind": "record", "type_key": "album"},
            {"key": "people", "label": "People in it", "kind": "tags"},
            {"key": "address", "label": "Address", "kind": "link"},
        ),
        *(
            {"op": "records.create", "key": key, "type_key": type_key, "data": data}
            for key, type_key, data in (
                ("summer", "album", {"title": "Лето"}),
                ("winter", "album", {"title": "Зима"}),
                ("windows", "chore", {"title": "Windows", "turn": people["Mira"]}),
                ("bins", "chore", {"title": "Bins", "turn": people["Robin"]}),
            )
        ),
    ]


def assert_shape(case, resources, rows, reply, people):
    if "reply" in case:
        assert case["reply"].casefold() in reply.casefold(), "The answer misses what was asked"
    if "entry" in case:
        wanted = dict(case["entry"])
        added = [r for r in rows(wanted.pop("type_key")) if r["key"] not in ("windows", "bins")]
        assert len(added) == 1, f"Expected one new entry, got {len(added)}"
        shown = {**added[0]["body"]["data"], **added[0].get("titles", {})}
        names = {key: name for name, key in people.items()}
        shown = {k: names.get(v, v) if isinstance(v, str) else v for k, v in shown.items()}
        for key, value in wanted.items():
            assert shown.get(key) == value, f"{key} is {shown.get(key)}, not {value}"
    if "group_by" in case:
        queries = [r["body"] for r in resources if r["kind"] == "query"]
        assert any((q["group_by"] or {}).get("field") == case["group_by"] for q in queries), "Not grouped"
    if "kinds" in case:
        fields = [f for r in resources if r["kind"] == "type" for f in r["body"]["fields"]]
        missing = Counter(case["kinds"]) - Counter(f["kind"] for f in fields)
        assert not missing, f"Missing {dict(missing)}; got {[(f['key'], f['kind']) for f in fields]}"
        if "limits" in case:
            found = [[f["min"], f["max"]] for f in fields if f["kind"] == "number"]
            assert case["limits"] in found, f"Limits are {found}"
    if "block" in case:
        shown = [c["kind"] for r in resources if r["kind"] == "page" for c in r["body"]["components"]]
        assert case["block"] in shown, f"The page shows {shown}"
