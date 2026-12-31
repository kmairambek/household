"""What an assistant connected through /mcp may see and must not break."""

import pytest

from household.kernel import KernelError, execute
from household.mcp import call_tool
from household.models import Resource
from household_sdk.contracts import ChangeRequest


def field(key, **extra):
    return {"key": key, "label": key.title(), "kind": "text", **extra}


@pytest.fixture
def home(owner):
    owner.household.name = "Quimby Manor"
    owner.household.save()
    operations = [
        {
            "op": "schema.put_type",
            "key": "book",
            "definition": {
                "label": "Book",
                "plural": "Books",
                "title_field": "title",
                "fields": [
                    field("title", required=True),
                    field("code", sealed=True),
                    field("shelf"),
                ],
            },
        },
        {
            "op": "records.create",
            "key": "one",
            "type_key": "book",
            "data": {"title": "Atlas", "code": "sealed-canary", "shelf": "Top"},
        },
        {
            "op": "query.save",
            "key": "coded",
            "definition": {"type_key": "book", "where": [{"field": "code", "op": "contains", "value": "s"}]},
        },
        {
            "op": "ui.put_page",
            "key": "books",
            "definition": {
                "title": "Books",
                "components": [
                    {
                        "key": "all",
                        "kind": "table",
                        "title": "All",
                        "type_key": "book",
                        "fields": ["title", "code"],
                    },
                    {"key": "coded", "kind": "list", "title": "Coded", "query_key": "coded"},
                    {"key": "add", "kind": "form", "title": "Add", "type_key": "book"},
                ],
            },
        },
    ]
    execute(
        owner,
        ChangeRequest(
            expected_version=0, idempotency_key="mcp-setup", summary="Setup", operations=operations
        ),
    )
    owner.household.refresh_from_db()
    return owner


def shown(result, kind, key):
    return next(r["body"] for r in result["resources"] if (r["kind"], r["key"]) == (kind, key))


def test_sealed_parts_and_names_stay_inside(home):
    result = call_tool(home, "describe_household", {})
    assert "sealed-canary" not in str(result) and "Quimby" not in str(result) and "Alex" not in str(result)
    assert [f["key"] for f in shown(result, "type", "book")["fields"]] == ["title", "shelf"]
    page = shown(result, "page", "books")
    assert [(c["key"], c["fields"]) for c in page["components"]] == [("all", ["title"]), ("add", [])]
    assert not [r for r in result["resources"] if r["kind"] == "query"]
    rows = call_tool(home, "find_entries", {"type_key": "book"})["rows"]
    assert rows[0]["body"]["data"] == {"title": "Atlas", "shelf": "Top"}
    with pytest.raises(KernelError) as refused:
        call_tool(
            home,
            "find_entries",
            {"type_key": "book", "where": [{"field": "code", "op": "contains", "value": "s"}]},
        )
    assert refused.value.code == "forbidden"


def test_rewriting_a_collection_or_page_keeps_its_sealed_parts(home):
    result = call_tool(home, "describe_household", {})
    collection, page = shown(result, "type", "book"), shown(result, "page", "books")
    collection["fields"].append(field("lent"))
    page["title"] = "Our books"
    proposal = call_tool(
        home,
        "propose_change",
        {
            "summary": "Lending",
            "operations": [
                {"op": "schema.put_type", "key": "book", "definition": collection},
                {"op": "ui.put_page", "key": "books", "definition": page},
            ],
        },
    )
    assert "sealed" in proposal["note"]
    before = Resource.objects.get(kind="page").body
    assert before["title"] == "Books"
    call_tool(home, "apply_change", {"proposal_id": proposal["proposal_id"]})
    kept = Resource.objects.get(kind="type").body["fields"]
    assert [f["key"] for f in kept] == ["title", "code", "shelf", "lent"]
    after = Resource.objects.get(kind="page").body
    assert after["title"] == "Our books" and after["components"] == before["components"]


def test_a_sealed_name_cannot_be_taken_over(home):
    collection = shown(call_tool(home, "describe_household", {}), "type", "book")
    collection["fields"].append(field("code"))
    with pytest.raises(KernelError) as refused:
        call_tool(
            home,
            "propose_change",
            {
                "summary": "x",
                "operations": [{"op": "schema.put_type", "key": "book", "definition": collection}],
            },
        )
    assert refused.value.code == "already_exists"


def test_a_proposal_belongs_to_one_person_and_notices_later_changes(home, django_user_model):
    from household.models import Member

    change = {"op": "records.update", "key": "one", "data": {"shelf": "Low"}}
    proposal = call_tool(home, "propose_change", {"summary": "Move it", "operations": [change]})
    other = Member.objects.create(
        user=django_user_model.objects.create_user("second"), household=home.household, role="adult"
    )
    with pytest.raises(KernelError) as refused:
        call_tool(other, "apply_change", {"proposal_id": proposal["proposal_id"]})
    assert refused.value.code == "proposal_expired"
    execute(
        other,
        ChangeRequest(
            expected_version=1, idempotency_key="meanwhile", summary="Meanwhile", operations=[change]
        ),
    )
    with pytest.raises(KernelError) as refused:
        call_tool(home, "apply_change", {"proposal_id": proposal["proposal_id"]})
    assert refused.value.code == "version_conflict"


def test_people_and_linked_entries_have_no_names_outside(home):
    people = [
        field("title", required=True),
        {"key": "who", "label": "Who", "kind": "member"},
        {"key": "book", "label": "Book", "kind": "record", "type_key": "book"},
    ]
    operations = [
        {
            "op": "schema.put_type",
            "key": "loan",
            "definition": {"label": "Loan", "plural": "Loans", "title_field": "title", "fields": people},
        },
        {
            "op": "records.create",
            "key": "first",
            "type_key": "loan",
            "data": {"title": "First", "who": f"member_{home.pk}", "book": "one"},
        },
    ]
    proposal = call_tool(home, "propose_change", {"summary": "Loans", "operations": operations})
    home.household.refresh_from_db()
    call_tool(home, "apply_change", {"proposal_id": proposal["proposal_id"]})
    home.household.refresh_from_db()
    assert call_tool(home, "describe_household", {})["members"] == [{"key": f"member_{home.pk}", "you": True}]
    query = {"type_key": "loan", "aggregate": "count", "group_by": {"field": "who"}}
    found = call_tool(home, "find_entries", query)
    assert found["rows"][0]["titles"] == {"book": "Atlas"}
    assert found["groups"][0]["label"] == f"member_{home.pk}" and "Alex" not in str(found)
