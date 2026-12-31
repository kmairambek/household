import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from pydantic import ValidationError

from household.kernel import KernelError, describe, execute, query_rows, undo
from household.models import ChangeSet, Household, Member, Notification, Resource
from household.workflows import notifications, run_for_member
from household_sdk.contracts import ChangeRequest, Query, UndoRequest
from tests.sample_space import sample_space


def apply(actor, ops, version=None, key=None):
    version = Household.objects.get(pk=actor.household_id).version if version is None else version
    return execute(
        actor,
        ChangeRequest.model_validate(
            {
                "expected_version": version,
                "idempotency_key": key or str(uuid.uuid4()),
                "summary": "Test change",
                "operations": ops,
            }
        ),
    )


def make_type(policy=None, fields=None):
    return {
        "op": "schema.put_type",
        "key": "note",
        "definition": {
            "label": "Note",
            "plural": "Notes",
            "title_field": "title",
            "policy": policy or {"read": "household", "write": "household"},
            "fields": fields or [{"key": "title", "label": "Title", "kind": "text", "required": True}],
        },
    }


def record(key="first", **kwargs):
    return {"op": "records.create", "key": key, "type_key": "note", "data": {"title": "Hello"}, **kwargs}


def member(owner, role="member"):
    user = get_user_model().objects.create_user(str(uuid.uuid4()))
    return Member.objects.create(user=user, household=owner.household, role=role)


def test_garage_atomic_undo_and_redo(owner):
    result = execute(owner, sample_space(0, "example-key"), "example")
    assert result["version"] == 1
    assert Resource.objects.filter(archived=False).count() == 10
    assert query_rows(owner, Query(type_key="vehicle"))["total"] == 1
    reverted = undo(owner, result["id"], UndoRequest(expected_version=1, idempotency_key="undo-example"))
    assert Resource.objects.filter(archived=False).count() == 0
    undo(owner, reverted["id"], UndoRequest(expected_version=2, idempotency_key="redo-example"))
    assert query_rows(owner, Query(type_key="vehicle"))["total"] == 1


def test_failure_rolls_back_schema_data_and_history(owner):
    with pytest.raises(KernelError, match="Unknown record field"):
        apply(owner, [make_type(), record(data={"title": "OK", "malicious": "x"})])
    assert Resource.objects.count() == ChangeSet.objects.count() == 0
    assert Household.objects.get(pk=owner.household_id).version == 0


def test_idempotency_and_conflicting_reuse(owner):
    request = sample_space(0, "unique-key")
    first = execute(owner, request)
    assert execute(owner, request) == first
    assert ChangeSet.objects.count() == 1
    with pytest.raises(KernelError) as exc:
        execute(owner, request.model_copy(update={"summary": "different"}))
    assert exc.value.code == "idempotency_conflict"


def test_stale_version_and_undo_do_not_overwrite(owner):
    first = apply(owner, [make_type(), record()])
    apply(owner, [{"op": "records.update", "key": "first", "data": {"title": "Newer"}}])
    with pytest.raises(KernelError) as exc:
        undo(owner, first["id"], UndoRequest(expected_version=2, idempotency_key="stale-undo"))
    assert exc.value.code == "undo_conflict" and exc.value.params["names"] == "Newer"
    with pytest.raises(KernelError) as exc:
        apply(owner, [{"op": "records.update", "key": "first", "data": {"title": "Older"}}], version=1)
    assert exc.value.code == "version_conflict" and exc.value.params["names"] == "Newer"
    assert Resource.objects.get(key="first").body["data"]["title"] == "Newer"


def test_cross_household_reads_writes_links_and_undo(owner, another_home):
    first = apply(owner, [make_type(), record()])
    assert describe(another_home)["resources"] == []
    for operation in [
        {"op": "records.update", "key": "first", "data": {"title": "Attack"}},
        {"op": "records.archive", "key": "first"},
    ]:
        with pytest.raises(KernelError):
            apply(another_home, [operation])
    with pytest.raises(KernelError):
        query_rows(another_home, Query(type_key="note"))
    with pytest.raises(KernelError):
        undo(another_home, first["id"], UndoRequest(expected_version=1, idempotency_key="cross-undo"))


def test_private_records_and_fields_never_leak_via_queries(owner):
    child = member(owner)
    fields = [
        {"key": "title", "label": "Title", "kind": "text"},
        {"key": "secret", "label": "Secret", "kind": "money", "read": "adults"},
    ]
    apply(
        owner,
        [
            make_type(fields=fields),
            record(data={"title": "Public", "secret": "20.00"}),
            record("private", visibility="private"),
            record("adult", visibility="adults"),
        ],
    )
    result = query_rows(child, Query(type_key="note", aggregate="count"))
    assert result["value"] == 1
    assert result["rows"][0]["body"]["data"] == {"title": "Public"}
    with pytest.raises(KernelError):
        query_rows(child, Query(type_key="note", aggregate="sum", aggregate_field="secret"))
    with pytest.raises(KernelError):
        query_rows(
            child,
            Query.model_validate(
                {"type_key": "note", "where": [{"field": "secret", "op": "eq", "value": "20.00"}]}
            ),
        )
    with pytest.raises(KernelError):
        apply(child, [{"op": "records.update", "key": "first", "data": {"secret": "10.00"}}])
    # Updating a permitted field retains hidden data without disclosing it.
    apply(child, [{"op": "records.update", "key": "first", "data": {"title": "Edited"}}])
    assert query_rows(owner, Query(type_key="note"))["rows"][0]["body"]["data"]["secret"] == "20.00"


def test_no_permission_widening_or_arbitrary_code(owner):
    apply(owner, [make_type(policy={"read": "private", "write": "private"})])
    with pytest.raises(KernelError, match="fixed once it exists"):
        apply(owner, [make_type()])
    with pytest.raises(ValidationError):
        ChangeRequest.model_validate(
            {
                "expected_version": 1,
                "idempotency_key": "attack-key",
                "summary": "x",
                "operations": [{"op": "execute_sql", "sql": "DROP TABLE"}],
            }
        )
    with pytest.raises(ValidationError):
        Query.model_validate(
            {"type_key": "note", "where": [{"field": "title__regex", "op": "regex", "value": ".*"}]}
        )


@pytest.mark.parametrize("value", [12.2, "NaN", "Infinity", "1.001", "99999999999999999999999"])
def test_money_rejects_float_and_unbounded_values(owner, value):
    fields = [{"key": "title", "label": "Title", "kind": "money"}]
    with pytest.raises(KernelError):
        apply(owner, [make_type(fields=fields), record(data={"title": value})])


def test_exact_money_aggregation_before_limit(owner):
    apply(
        owner,
        [
            make_type(fields=[{"key": "title", "label": "Amount", "kind": "money"}]),
            record(data={"title": "0.10"}),
            record("second", data={"title": "0.20"}),
        ],
    )
    result = query_rows(owner, Query(type_key="note", aggregate="sum", aggregate_field="title", limit=1))
    assert result["value"] == "0.30" and result["truncated"]


def test_member_cannot_configure_and_viewer_cannot_write(owner):
    child, viewer = member(owner), member(owner, "viewer")
    with pytest.raises(KernelError):
        apply(child, [make_type()])
    apply(owner, [make_type()])
    apply(child, [record()])
    with pytest.raises(KernelError):
        apply(viewer, [record("second")])


def test_field_addition_and_archive_are_reversible(owner):
    apply(owner, [make_type(), record()])
    op = make_type()
    op["definition"]["fields"].append({"key": "extra", "label": "Extra", "kind": "date"})
    apply(owner, [op])
    archived = apply(owner, [{"op": "records.archive", "key": "first"}])
    assert query_rows(owner, Query(type_key="note"))["total"] == 0
    undo(owner, archived["id"], UndoRequest(expected_version=3, idempotency_key="archive-undo"))
    assert query_rows(owner, Query(type_key="note"))["total"] == 1


def test_workflow_deduplicates_and_rechecks_visibility(owner):
    execute(owner, sample_space(0, "workflow-example"))
    member(owner, "adult")
    assert run_for_member(owner, date.today()) == 2
    assert run_for_member(owner, date.today()) == 0
    assert len(notifications(owner)) == 1
    apply(owner, [{"op": "records.archive", "key": "insurance"}])
    assert notifications(owner) == []
    assert Notification.objects.count() == 2


def test_cloud_context_excludes_sealed_fields_and_page_text(owner):
    fields = [
        {"key": "title", "label": "Title", "kind": "text"},
        {"key": "secret", "label": "Secret", "kind": "text", "sealed": True},
    ]
    apply(owner, [make_type(fields=fields), record(data={"title": "Public", "secret": "Sealed value"})])
    context = describe(owner, cloud=True)
    assert [f["key"] for f in context["resources"][0]["body"]["fields"]] == ["title"]
    assert "Sealed value" not in str(context)
    assert query_rows(owner, Query(type_key="note"), cloud=True)["rows"][0]["body"]["data"] == {
        "title": "Public"
    }


@pytest.mark.django_db(transaction=True)
def test_postgres_concurrent_changes_one_winner(owner):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")

    def writer(key):
        close_old_connections()
        try:
            return apply(Member.objects.get(pk=owner.id), [make_type()], version=0, key=key)["version"]
        except KernelError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(writer, ["writer-one", "writer-two"]))
    assert sorted(map(str, results)) == ["1", "version_conflict"]
    assert ChangeSet.objects.count() == 1


def test_undo_reduces_reverted_suffix_and_blocks_double_application(owner):
    first = apply(owner, [make_type(), record()])
    second = apply(owner, [{"op": "records.update", "key": "first", "data": {"title": "Second"}}])
    reverted = undo(owner, second["id"], UndoRequest(expected_version=2, idempotency_key="undo-second-edit"))
    assert Resource.objects.get(kind="record", key="first").body["data"]["title"] == "Hello"
    removed = undo(
        owner, first["id"], UndoRequest(expected_version=3, idempotency_key="undo-first-after-second")
    )
    assert not Resource.objects.filter(archived=False).exists()
    with pytest.raises(KernelError) as error:
        undo(owner, first["id"], UndoRequest(expected_version=4, idempotency_key="undo-first-again"))
    assert error.value.code == "undo_conflict"
    assert ChangeSet.objects.count() == 4
    assert removed["version"] == 4 and reverted["version"] == 3


def test_undo_redo_pairs_remain_an_effect_until_reverted(owner):
    first = apply(owner, [make_type()])
    second = apply(owner, [record()])
    reversed_second = undo(
        owner, second["id"], UndoRequest(expected_version=2, idempotency_key="reverse-second")
    )
    redone = undo(
        owner, reversed_second["id"], UndoRequest(expected_version=3, idempotency_key="redo-second")
    )
    with pytest.raises(KernelError) as error:
        undo(owner, first["id"], UndoRequest(expected_version=4, idempotency_key="first-while-redone"))
    assert error.value.code == "undo_entries"
    assert error.value.params == {"collection": "Notes", "count": 1}
    undo(owner, redone["id"], UndoRequest(expected_version=4, idempotency_key="reverse-redone"))
    undo(owner, first["id"], UndoRequest(expected_version=5, idempotency_key="first-after-redone"))
    assert not Resource.objects.filter(archived=False).exists()


def test_undo_cannot_skip_another_members_change(owner):
    other = member(owner)
    first = apply(owner, [make_type(), record()])
    second = apply(other, [{"op": "records.update", "key": "first", "data": {"title": "Other member edit"}}])
    with pytest.raises(KernelError) as error:
        undo(owner, first["id"], UndoRequest(expected_version=2, idempotency_key="skip-other-member"))
    assert error.value.code == "undo_conflict"
    with pytest.raises(KernelError) as error:
        undo(
            owner,
            second["id"],
            UndoRequest(expected_version=2, idempotency_key="undo-other-members-own-change"),
        )
    assert error.value.code == "not_found"
    undo(other, second["id"], UndoRequest(expected_version=2, idempotency_key="member-reverts-own-change"))
    undo(owner, first["id"], UndoRequest(expected_version=3, idempotency_key="owner-reverts-after-member"))
    assert not Resource.objects.filter(archived=False).exists()


def test_balanced_undo_suffix_still_checks_current_snapshot(owner):
    first = apply(owner, [make_type(), record()])
    second = apply(owner, [record("second")])
    undo(owner, second["id"], UndoRequest(expected_version=2, idempotency_key="revert-second-before-drift"))
    obj = Resource.objects.get(kind="record", key="first")
    obj.body["data"]["title"] = "Untracked drift"
    obj.save()
    with pytest.raises(KernelError) as error:
        undo(owner, first["id"], UndoRequest(expected_version=3, idempotency_key="undo-drifted-snapshot"))
    assert error.value.code == "undo_conflict"
    assert obj.body["data"]["title"] == "Untracked drift"


def test_history_offers_undo_for_changes_nothing_touched_since(owner):
    from household.kernel import undoable

    apply(owner, [make_type()])
    second = apply(owner, [record()])
    apply(owner, [record("other")])
    undo(owner, second["id"], UndoRequest(expected_version=3, idempotency_key="candidate-reverse-second"))
    apply(owner, [{"op": "records.update", "key": "other", "data": {"title": "Later"}}])
    changes = list(ChangeSet.objects.order_by("version"))
    # The new type and the undone entry, its undo, and the last edit. Not the edited entry's creation.
    assert [change.id in undoable(owner, changes) for change in changes] == [True, False, False, True, True]
