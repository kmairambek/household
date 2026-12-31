"""What a family needs for each purpose, run against the real contract and kernel.

A need without `gap` must work. A need with `gap` must fail for exactly the
reason it names: when a run closes it, this test fails until `gap` is deleted.

    uv run pytest tests/v1 -q -rx      # lists every open gap and its run

A need can involve several people. `before` is saved first by the same person. `meanwhile` is saved
by another adult after this person last read the household, unless `reread` is true. `as` is the role
that sends `operations`. `then` is another adult's later change, and `undo` takes this one back.
`keeps` lists the blocks a page must still hold, in order.
"""

import json
import re
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from pydantic import ValidationError

from household.attachments import inspect_file
from household.kernel import KernelError, execute, query_rows, undo
from household.models import Member, Resource
from household.template_catalog import TemplateInput, apply_templates
from household_sdk.contracts import ChangeRequest, ReadQuery, UndoRequest

ROOT = Path(__file__).resolve().parents[2]
PURPOSES = [
    json.loads(path.read_text()) for path in sorted(Path(__file__).with_name("purposes").glob("*.json"))
]
CASES = [
    pytest.param(purpose, need, id=f"{purpose['purpose'].split(' (')[0]}: {need['id']}")
    for purpose in PURPOSES
    for need in purpose["needs"]
]


def version_of(actor):
    actor.household.refresh_from_db()
    return actor.household.version


def someone(owner, role):
    user = get_user_model().objects.create_user(f"{role}-{owner.household.member_set.count()}")
    return Member.objects.create(user=user, household=owner.household, role=role)


def apply(owner, operations, key, version=None):
    request = ChangeRequest.model_validate(
        {
            "expected_version": version_of(owner) if version is None else version,
            "idempotency_key": key,
            "summary": key,
            "operations": operations,
        }
    )
    return execute(owner, request)


def screens():
    return "\n".join(
        path.read_text()
        for path in (ROOT / "frontend/src").rglob("*.ts*")
        if ".test." not in path.name and "test" not in path.parts and path.name != "types.ts"
    )


def attempt(owner, purpose, need):
    """Return why the need cannot be met, or an empty string when it works."""
    apply(owner, purpose["setup"], "purpose-setup")
    try:
        if "before" in need:
            apply(owner, need["before"], "purpose-before")
        if "operations" in need:
            actor = someone(owner, need["as"]) if "as" in need else owner
            other = someone(owner, "adult")
            read = version_of(owner)
            if "meanwhile" in need:
                apply(other, need["meanwhile"], "purpose-meanwhile")
            saved = apply(actor, need["operations"], "purpose-need", None if need.get("reread") else read)
            if "then" in need:
                apply(other, need["then"], "purpose-then")
            if need.get("undo"):
                request = UndoRequest(expected_version=version_of(owner), idempotency_key="purpose-undo")
                undo(actor, saved["id"], request)
            if "keeps" in need:
                page = Resource.objects.get(kind="page", key=need["keeps"]["page"])
                kept = [c["key"] for c in page.body["components"]]
                lost = [key for key in need["keeps"]["components"] if key not in kept]
                if lost:
                    return "lost " + ", ".join(lost)
                assert kept == need["keeps"]["components"]
        if "upload" in need:
            upload = need["upload"]
            head = bytes.fromhex(upload["prefix_hex"])
            inspect_file(head + b"\0" * (upload["megabytes"] * 1024 * 1024 - len(head)), upload["filename"])
        if "rows" in need:
            rows = need["rows"]
            body = {"type_key": rows["type_key"], "data": rows["data"], "visibility": "household"}
            Resource.objects.bulk_create(
                Resource(household=owner.household, owner=owner, kind="record", key=f"bulk_{i}", body=body)
                for i in range(rows["count"])
            )
        if "query" in need:
            query_rows(owner, ReadQuery.model_validate(need["query"]))
        if "apply_twice" in need:
            for index in (1, 2):
                owner.household.refresh_from_db()
                apply_templates(
                    owner,
                    TemplateInput(
                        keys=[need["apply_twice"]],
                        expected_version=owner.household.version,
                        idempotency_key=f"template-{index}",
                    ),
                )
    except KernelError as exc:
        return exc.code
    except ValidationError as exc:
        return "; ".join(".".join(map(str, e["loc"])) + ": " + e["msg"] for e in exc.errors())
    if "screen" in need and not re.search(
        rf"[\"'`]{re.escape(need['screen'])}[\"'`]|\b{need['screen']}:", screens()
    ):
        return f"no screen sends {need['screen']}"
    if "route" in need and not any(
        f'"{need["route"]}"' in path.read_text() for path in (ROOT / "household").glob("*.py")
    ):
        return f"no route {need['route']}"
    return ""


@pytest.mark.parametrize("purpose,need", CASES)
def test_need(owner, purpose, need):
    reason = attempt(owner, purpose, need)
    gap = need.get("gap")
    if not gap:
        assert reason == "", f"This used to work: {need['want']}"
        return
    assert reason, f"Gap closed: delete `gap` from {need['id']} in tests/v1/purposes"
    assert gap["blocked_by"] in reason, f"Blocked for another reason: {reason}"
    pytest.xfail(f"run {gap['run']}: {need['want']}")
