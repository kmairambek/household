import csv
import io

import pytest
from test_kernel import apply, make_type, member, record

from household.data_tools import ImportInput, export_rows, import_rows, record_detail, search_rows
from household.kernel import KernelError, query_rows, undo
from household.models import Household, Resource
from household_sdk.contracts import Query, UndoRequest


def request(version, text, key="csv-batch-test"):
    return ImportInput(type_key="note", csv=text, expected_version=version, idempotency_key=key)


def test_a_large_file_is_one_change_that_one_undo_takes_back(owner):
    apply(owner, [make_type()])
    data = request(1, "title\n" + "\n".join(f"Note {i}" for i in range(1200)))
    first = import_rows(owner, data)
    assert (first["created"], len(first["changes"]), first["version"]) == (1200, 1, 2)
    assert import_rows(owner, data) == first
    exported = export_rows(owner, "note")
    assert exported["total"] == 1200
    assert exported["csv"].splitlines()[-1] == "Note 1199"
    back = undo(
        owner, first["changes"][0]["id"], UndoRequest(expected_version=2, idempotency_key="undo-import")
    )
    assert query_rows(owner, Query(type_key="note"))["total"] == 0
    # Undoing the undo brings every entry back.
    undo(owner, back["id"], UndoRequest(expected_version=3, idempotency_key="redo-import"))
    assert query_rows(owner, Query(type_key="note"))["total"] == 1200


def test_an_import_checks_links_and_rights_like_a_single_entry(owner):
    private = {"key": "secret", "label": "Secret", "kind": "text", "read": "adults"}
    title = {"key": "title", "label": "Title", "kind": "text", "required": True}
    place = {"key": "place", "label": "Place", "kind": "record", "type_key": "spot"}
    apply(owner, [{**make_type(), "key": "spot"}, make_type(fields=[title, place, private])])
    apply(owner, [{"op": "records.create", "key": "loft", "type_key": "spot", "data": {"title": "Loft"}}])
    assert import_rows(owner, request(2, "title,place\nLamp,Loft"))["created"] == 1
    for text, code, person in (
        ("title,place\nLamp,Cellar", "no_match", owner),
        ("title,place\n,Loft", "invalid_record", owner),
        ("title,secret\nLamp,x", "csv_headers", member(owner, "child")),
        ("title\nLamp", "forbidden", member(owner, "viewer")),
    ):
        with pytest.raises(KernelError) as error:
            import_rows(person, request(3, text, f"csv-refused-{code}-{person.role}"))
        assert error.value.code == code
    assert Household.objects.get(pk=owner.household_id).version == 3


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
    assert exported["Title"] == "'=SUM(A1)"
    assert exported["Done"] == "true"


def test_columns_are_named_as_on_the_screen_and_an_export_can_be_imported_again(owner):
    fields = [
        {"key": "field_1a", "label": "What it was", "kind": "text", "required": True},
        {"key": "field_2b", "label": "=Total", "kind": "number"},
        {"key": "field_3c", "label": "Note", "kind": "text"},
        {"key": "field_4d", "label": "note", "kind": "text"},
    ]
    definition = make_type(fields=fields)
    definition["definition"]["title_field"] = "field_1a"
    apply(owner, [definition])
    import_rows(owner, request(1, "what  IT was,=Total,field_3c,field_4d\nBoiler,2,a,b"))
    text = export_rows(owner, "note")["csv"]
    # No formula in the first line either, and two fields with one name keep their own keys.
    assert text.splitlines()[0] == "What it was,'=Total,field_3c,field_4d"
    import_rows(owner, request(2, text, "csv-the-export-again"))
    rows = [row["body"]["data"] for row in query_rows(owner, Query(type_key="note"))["rows"]]
    assert rows == [{"field_1a": "Boiler", "field_2b": 2, "field_3c": "a", "field_4d": "b"}] * 2


def test_text_that_looks_like_a_formula_survives_an_export_and_import(owner):
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "mood", "label": "Mood", "kind": "choice", "options": ["+1", "Fine"]},
        {"key": "marks", "label": "Marks", "kind": "tags"},
    ]
    data = {"title": "-5 degrees", "mood": "+1", "marks": ["-cold", "ice"]}
    apply(owner, [make_type(fields=fields), record("one", data=data)])
    text = export_rows(owner, "note")["csv"]
    assert text.splitlines()[1] == "'-5 degrees,'+1,\"'-cold, ice\""
    import_rows(owner, request(1, text))
    assert [row["body"]["data"] for row in query_rows(owner, Query(type_key="note"))["rows"]] == [data] * 2


def test_a_hidden_column_looks_like_one_that_does_not_exist(owner):
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "secret", "label": "Secret", "kind": "text", "read": "adults"},
    ]
    apply(owner, [make_type(fields=fields)])
    for name in ("secret", "Secret", "nowhere"):
        with pytest.raises(KernelError) as error:
            import_rows(member(owner, "child"), request(1, f"title,{name}\nOne,x", "csv-hidden-column"))
        assert (error.value.code, error.value.params) == ("csv_headers", {"name": name})


@pytest.mark.parametrize(
    "text,code",
    [
        ("title,title\na,b", "csv_headers"),
        ("unknown\nx", "csv_headers"),
        ("title\n", "csv_empty"),
        ("title\n" + "\n".join("a" for _ in range(5001)), "import_limit"),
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
