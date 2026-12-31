"""Does one message become a collection, its page and its reminder, and is an empty one asked about?"""

from tests.evals import purpose_support
from tests.evals.purpose_support import load, seed_operations  # noqa: F401

CASES = load("spaces.jsonl")


def assert_shape(case, resources):
    purpose_support.assert_shape(case, resources)
    shown = {c["kind"] for r in resources if r["kind"] == "page" for c in r["body"]["components"]}
    missing = set(case.get("blocks", [])) - shown
    assert not missing, f"The page lacks {sorted(missing)}"
    rules = [r["body"] for r in resources if r["kind"] == "workflow"]
    assert len(rules) == ("rule" in case), f"Got {len(rules)} reminders"
    if rules:
        said = {**rules[0], **(rules[0]["every"] or {})}
        wrong = {key: said.get(key) for key, value in case["rule"].items() if said.get(key) != value}
        assert not wrong, f"Differs: {wrong}"
