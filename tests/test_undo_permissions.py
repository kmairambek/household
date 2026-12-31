import pytest
from django.contrib.auth import get_user_model

from household.kernel import KernelError, execute, undo
from household.models import Member
from household_sdk.contracts import ChangeRequest, UndoRequest


def apply(actor, version, key, operations):
    return execute(
        actor,
        ChangeRequest.model_validate(
            {
                "expected_version": version,
                "idempotency_key": key,
                "summary": "Permission test",
                "operations": operations,
            }
        ),
    )


def test_undo_rechecks_field_permissions_after_role_revocation(owner):
    apply(
        owner,
        0,
        "private-field-setup",
        [
            {
                "op": "schema.put_type",
                "key": "entry",
                "definition": {
                    "label": "Entry",
                    "plural": "Entries",
                    "title_field": "title",
                    "policy": {"write": "household"},
                    "fields": [
                        {"key": "title", "label": "Title", "kind": "text"},
                        {"key": "secret", "label": "Secret", "kind": "text", "read": "adults"},
                    ],
                },
            },
            {
                "op": "records.create",
                "key": "one",
                "type_key": "entry",
                "data": {"title": "Shared", "secret": "Before"},
            },
        ],
    )
    result = apply(
        owner,
        1,
        "private-field-update",
        [{"op": "records.update", "key": "one", "data": {"secret": "After"}}],
    )
    Member.objects.filter(pk=owner.pk).update(role="member")
    with pytest.raises(KernelError) as error:
        undo(owner, result["id"], UndoRequest(expected_version=2, idempotency_key="revoked-undo"))
    assert error.value.code == "forbidden"


def test_member_owned_links_can_be_undone(owner):
    user = get_user_model().objects.create_user("link-member")
    member = Member.objects.create(household=owner.household, user=user, role="member")
    apply(
        owner,
        0,
        "member-link-setup",
        [
            {
                "op": "schema.put_type",
                "key": "entry",
                "definition": {
                    "label": "Entry",
                    "plural": "Entries",
                    "title_field": "title",
                    "policy": {"write": "household"},
                    "fields": [{"key": "title", "label": "Title", "kind": "text"}],
                },
            },
            {
                "op": "schema.put_relation",
                "key": "related",
                "label": "Related",
                "from_type": "entry",
                "to_type": "entry",
            },
            {"op": "records.create", "key": "one", "type_key": "entry", "data": {"title": "One"}},
            {"op": "records.create", "key": "two", "type_key": "entry", "data": {"title": "Two"}},
        ],
    )
    result = apply(
        member,
        1,
        "member-link-write",
        [
            {
                "op": "records.link",
                "key": "link",
                "relation_key": "related",
                "from_key": "one",
                "to_key": "two",
            }
        ],
    )
    reverted = undo(member, result["id"], UndoRequest(expected_version=2, idempotency_key="member-link-undo"))
    assert reverted["version"] == 3
