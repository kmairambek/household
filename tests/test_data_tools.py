import csv
import io

import pytest
from test_kernel import apply, make_type, member, record

from household.data_tools import ImportInput, export_rows, import_rows, record_detail, search_rows
from household.kernel import KernelError, query_rows
from household.models import Household, Resource
from household_sdk.contracts import Query


def request(version, text, key="csv-batch-test"):
    return ImportInput(type_key="note", csv=text, expected_version=version, idempotency_key=key)


def test_csv_batches_are_atomic_and_replayable(owner):
    apply(owner, [make_type()])
    data = request(1, "title\n" + "\n".join(f"Note {i}" for i in range(85)))
    first = import_rows(owner, data)
    assert first["created"] == 85
    assert len(first["changes"]) == 3
    assert import_rows(owner, data) == first
    assert Resource.objects.filter(kind="record").count() == 85
    assert Household.objects.get(pk=owner.household_id).version == 4
    assert export_rows(owner, "note")["total"] == 85


def test_invalid_late_csv_row_writes_nothing(owner):
    apply(owner, [make_type()])
    data = request(1, "title\n" + "\n".join(f"Note {i}" for i in range(45)) + "\nlast,extra")
    with pytest.raises(KernelError) as error:
        import_rows(owner, data)
    assert error.value.code == "csv_row"
    assert Resource.objects.filter(kind="record").count() == 0
    assert Household.objects.get(pk=owner.household_id).version == 1


def test_csv_reused_key_cannot_change_values_and_a_later_save_does_not_block_import(owner):
    apply(owner, [make_type()])
    import_rows(owner, request(1, "title\nOne"))
    with pytest.raises(KernelError) as error:
        import_rows(owner, request(1, "title\nTwo"))
    assert error.value.code == "idempotency_conflict"
    import_rows(owner, request(1, "title\nThree", "csv-after-another-save"))
    rows = query_rows(owner, Query(type_key="note", order_by="title"))["rows"]
    assert [row["body"]["data"]["title"] for row in rows] == ["One", "Three"]


def test_csv_coercion_and_spreadsheet_formula_protection(owner):
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "amount", "label": "Amount", "kind": "number"},
        {"key": "done", "label": "Done", "kind": "boolean"},
        {"key": "price", "label": "Price", "kind": "money"},
    ]
    apply(owner, [make_type(fields=fields)])
    import_rows(owner, request(1, "title,amount,done,price\n=SUM(A1),2.5,true,3.00"))
    row = query_rows(owner, Query(type_key="note"))["rows"][0]["body"]["data"]
    assert row == {"title": "=SUM(A1)", "amount": 2.5, "done": True, "price": "3.00"}
    exported = list(csv.DictReader(io.StringIO(export_rows(owner, "note")["csv"])))[0]
    assert exported["title"] == "'=SUM(A1)"
    assert exported["done"] == "true"


@pytest.mark.parametrize(
    "text,code",
    [
        ("title,title\na,b", "csv_headers"),
        ("unknown\nx", "csv_headers"),
        ("title\n", "csv_empty"),
        ("title\n" + "\n".join("a" for _ in range(201)), "import_limit"),
    ],
)
def test_csv_input_limits(owner, text, code):
    apply(owner, [make_type()])
    with pytest.raises(KernelError) as error:
        import_rows(owner, request(1, text))
    assert error.value.code == code


def test_data_tools_follow_household_and_field_permissions(owner, another_home):
    viewer = member(owner, "viewer")
    apply(
        owner,
        [
            make_type(
                fields=[
                    {"key": "title", "label": "Title", "kind": "text", "required": True},
                    {"key": "secret", "label": "Secret", "kind": "text", "read": "adults"},
                ]
            ),
            record("shared", data={"title": "Молоко", "secret": "hidden"}),
            record("private", visibility="private", data={"title": "Молоко private", "secret": "hidden"}),
        ],
    )
    assert export_rows(viewer, "note")["total"] == 1
    assert "hidden" not in export_rows(viewer, "note")["csv"]
    results = search_rows(viewer, "молоко")
    assert [r["record"]["key"] for r in results["items"]] == ["shared"]
    assert "secret" not in record_detail(viewer, "shared")["record"]["body"]["data"]
    for actor, key in [(viewer, "private"), (another_home, "shared")]:
        with pytest.raises(KernelError):
            record_detail(actor, key)
    with pytest.raises(KernelError):
        import_rows(viewer, request(1, "title\nUnauthorized"))
    assert search_rows(another_home, "Молоко")["items"] == []


def test_csv_replay_binds_the_entire_file_not_just_first_batch(owner):
    apply(owner, [make_type()])
    original = "title\n" + "\n".join(f"Note {i}" for i in range(40))
    import_rows(owner, request(1, original))
    with pytest.raises(KernelError) as error:
        import_rows(owner, request(1, original + "\nInjected extra row"))
    assert error.value.code == "idempotency_conflict"
    assert Resource.objects.filter(kind="record").count() == 40


def test_csv_oversized_header_and_unclosed_quote_return_controlled_errors(owner):
    apply(owner, [make_type()])
    for text in ["x" * 140000 + "\nvalue", 'title\n"unfinished']:
        with pytest.raises(KernelError) as error:
            import_rows(owner, request(1, text))
        assert error.value.code == "csv_format"
    assert Resource.objects.filter(kind="record").count() == 0
