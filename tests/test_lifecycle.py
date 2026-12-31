"""Deletion, retention and exports exercise current authority and private bytes."""

import json
import uuid
import zipfile
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import DatabaseError
from django.utils import timezone
from test_accounts import make_invite, request_for
from test_kernel import apply, make_type, member, record
from test_passkeys import enroll

from household.accounts import account_snapshot, create_household, key_hash, remember_session, user_for
from household.api import actor_for
from household.attachment_models import FileObject
from household.attachments import object_path
from household.integration_models import Webhook, WebhookDelivery
from household.integrations import token_actor
from household.kernel import KernelError, describe, undo
from household.lifecycle import (
    RETENTION,
    AccountProof,
    account_proof,
    build_export,
    delete_account,
    delete_household,
    purge_deleted_households,
    purge_household,
    restore_household,
)
from household.models import (
    AgentTurn,
    APIToken,
    ChangeSet,
    DeviceSession,
    Household,
    HouseholdInvite,
    Member,
    Passkey,
    Resource,
    UserPreference,
)
from household_sdk.contracts import UndoRequest


def proof(owner):
    owner.user.refresh_from_db()
    return owner.user_id, owner.user.password


def expired(owner):
    delete_household(owner, proof(owner), owner.household.name)
    Household.objects.filter(pk=owner.household_id).update(deleted_at=timezone.now() - RETENTION)


def archive_for(user):
    output = build_export(user)
    try:
        with zipfile.ZipFile(output) as archive:
            return {name: json.loads(archive.read(name)) for name in archive.namelist()}
    finally:
        output.close()


def test_soft_deletion_blocks_cached_actor_invites_tokens_and_preserves_restore(owner, another_home):
    apply(owner, [make_type(), record()])
    invite = make_invite(owner)
    raw = "hh_" + "a" * 43
    token = APIToken.objects.create(
        member=owner,
        key_hash=key_hash(raw),
        label="Old client",
        prefix=raw[:11],
        scopes=["read"],
        expires_at=timezone.now() + timedelta(days=2),
    )
    hook = Webhook.objects.create(
        household=owner.household,
        created_by=owner,
        label="Old hook",
        url="https://example.test/hook",
        events=["changes.committed"],
    )
    delivery = WebhookDelivery.objects.create(household=owner.household, webhook=hook, event_key="old-event")
    deleted = delete_household(owner, proof(owner), owner.household.name)
    assert deleted["purge_at"] > deleted["deleted_at"]
    for action in [lambda: describe(owner), lambda: apply(owner, [record("stale")])]:
        with pytest.raises(KernelError) as error:
            action()
        assert error.value.code == "household_deleted"
    request = request_for(owner.user)
    assert account_snapshot(request)["households"] == []
    assert account_snapshot(request)["deleted_households"][0]["id"] == str(owner.household_id)
    with pytest.raises(KernelError) as error:
        actor_for(request)
    assert error.value.code == "no_household"
    from household.accounts import accept_invite

    with pytest.raises(KernelError) as error:
        accept_invite(another_home.user, "hh_inv_" + "x" * 43)
    assert error.value.code == "invalid_invite"
    with pytest.raises(KernelError):
        token_actor("Bearer " + raw, "read")
    restore_household(proof(owner), owner.household_id)
    assert describe(owner)["resources"]
    invite.refresh_from_db()
    token.refresh_from_db()
    hook.refresh_from_db()
    delivery.refresh_from_db()
    assert invite.revoked_at and token.revoked_at and not hook.enabled and delivery.status == "cancelled"
    assert Member.objects.get(pk=owner.pk).is_active


def test_household_deletion_requires_current_owner_proof_and_exact_name(owner, another_home):
    child = member(owner)
    with pytest.raises(KernelError) as error:
        delete_household(owner, proof(owner), "Wrong name")
    assert error.value.code == "household_name_mismatch"
    with pytest.raises(KernelError) as error:
        delete_household(child, proof(child), owner.household.name)
    assert error.value.code == "forbidden"
    with pytest.raises(KernelError):
        delete_household(owner, proof(another_home), owner.household.name)
    delete_household(owner, proof(owner), owner.household.name)
    with pytest.raises(KernelError) as error:
        restore_household(proof(another_home), owner.household_id)
    assert error.value.status == 404
    with pytest.raises(KernelError):
        restore_household(proof(child), owner.household_id)
    Household.objects.filter(pk=owner.household_id).update(deleted_at=timezone.now() - RETENTION)
    with pytest.raises(KernelError) as error:
        restore_household(proof(owner), owner.household_id)
    assert error.value.code == "restore_expired"


def test_account_deletion_checks_every_household_before_any_revocation(owner):
    member(owner, role="owner")
    second = create_household(owner.user, "Second home")
    with pytest.raises(KernelError) as error:
        delete_account(proof(owner))
    assert error.value.code == "last_owner"
    assert error.value.params["household_id"] == str(second.household_id)
    assert Member.objects.filter(user=owner.user, is_active=True).count() == 2
    assert get_user_model().objects.get(pk=owner.user_id).is_active


def test_account_deletion_revokes_every_device_passkey_and_membership(owner):
    member(owner, role="owner")
    _, session = enroll(owner)
    remember_session(session, owner.user)
    make_invite(owner)
    token = APIToken.objects.create(
        member=owner, key_hash="x" * 64, expires_at=timezone.now() + timedelta(days=1)
    )
    apply(owner, [make_type(), record()])
    session_key = session.session.session_key
    delete_account(proof(owner))
    owner.user.refresh_from_db()
    assert owner.user.username.startswith("deleted-")
    assert not owner.user.is_active and not owner.user.has_usable_password()
    assert owner.user.first_name == owner.user.last_name == owner.user.email == ""
    assert not Session.objects.filter(pk=session_key).exists()
    assert not DeviceSession.objects.filter(user=owner.user, revoked_at=None).exists()
    assert not Passkey.objects.filter(user=owner.user, revoked_at=None).exists()
    assert not HouseholdInvite.objects.filter(created_by=owner, revoked_at=None).exists()
    assert not Member.objects.filter(user=owner.user, is_active=True).exists()
    token.refresh_from_db()
    assert token.revoked_at
    assert Resource.objects.filter(household=owner.household).exists()
    assert ChangeSet.objects.filter(actor=owner).exists()
    with pytest.raises(KernelError):
        describe(owner)
    with pytest.raises(KernelError):
        user_for(session)
    with pytest.raises(KernelError):
        create_household(owner.user, "Resurrection")


def test_account_proof_rechecks_password_and_passwordless_confirmation_fails_closed(owner):
    request = request_for(owner.user)
    with pytest.raises(KernelError) as error:
        account_proof(request, AccountProof(current_password="wrong"), "account_delete")
    assert error.value.code == "invalid_password"
    confirmed = account_proof(
        request, AccountProof(current_password="Household-test-password-42"), "account_delete"
    )
    owner.user.set_password("New-test-only-passphrase-389")
    owner.user.save()
    with pytest.raises(KernelError) as error:
        delete_account(confirmed)
    assert error.value.code == "credentials_changed"
    owner.user.set_unusable_password()
    owner.user.save()
    with pytest.raises(KernelError) as error:
        account_proof(request, AccountProof(confirmation_token="untrusted"), "account_delete")
    assert error.value.code == "telegram_token"


def test_export_filters_private_fields_records_other_homes_and_role_bound_history(owner, another_home):
    child = member(owner)
    fields = [
        {"key": "title", "label": "Title", "kind": "text"},
        {"key": "secret", "label": "Secret", "kind": "text", "read": "adults"},
    ]
    apply(
        owner,
        [
            make_type(fields=fields),
            record(data={"title": "Public", "secret": "not-for-child"}),
            record("private", visibility="private"),
            record("adults", visibility="adults"),
        ],
    )
    apply(child, [record("child")])
    for actor, key, role, message in [
        (owner, "owner-only", "owner", "Owner secret"),
        (child, "prior-role", "adult", "Earlier adult secret"),
        (child, "visible", "member", "Child reply"),
    ]:
        AgentTurn.objects.create(
            household=owner.household,
            actor=actor,
            key=key,
            request_hash=key,
            status="completed",
            result={"_permission_role": role, "message": message},
        )
    data = archive_for(child.user)
    assert set(data) == {"account.json", f"household-{owner.household_id}.json"}
    exported = data[f"household-{owner.household_id}.json"]
    assert {row["key"] for row in exported["records"]["note"]["rows"]} == {"first", "child"}
    assert exported["records"]["note"]["rows"][0]["body"]["data"] == {"title": "Public"}
    assert len(exported["receipts"]) == 1
    assert [reply["message"] for reply in exported["assistant_replies"]] == ["Child reply"]
    assert "not-for-child" not in json.dumps(data)
    assert str(another_home.household_id) not in json.dumps(data)


def test_export_includes_more_than_public_query_page_and_rate_limit_is_per_account(owner, another_home):
    apply(owner, [make_type()])
    Resource.objects.bulk_create(
        [
            Resource(
                household=owner.household,
                owner=owner,
                kind="record",
                key=f"r{i}",
                body={"type_key": "note", "visibility": "household", "data": {"title": str(i)}},
            )
            for i in range(201)
        ]
    )
    data = archive_for(owner.user)[f"household-{owner.household_id}.json"]
    assert len(data["records"]["note"]["rows"]) == 201
    assert not data["records"]["note"]["truncated"]
    with pytest.raises(KernelError) as error:
        build_export(owner.user)
    assert error.value.status == 429 and 590 <= error.value.params["retry_after"] <= 600
    assert archive_for(another_home.user)
    UserPreference.objects.filter(user=owner.user).update(
        last_export_at=timezone.now() - timedelta(minutes=10)
    )
    assert archive_for(owner.user)


def add_file(owner, tmp_path, settings):
    settings.ATTACHMENT_ROOT = tmp_path
    file = FileObject.objects.create(
        household=owner.household,
        actor=owner,
        record_key="first",
        filename="private.txt",
        mime_type="text/plain",
        size=4,
        sha256="x" * 64,
    )
    object_path(file.pk).write_bytes(b"data")
    return file


def test_purge_removes_expired_tenant_graph_and_files_and_preserves_other_home(
    owner, another_home, tmp_path, settings
):
    change = apply(owner, [make_type(), record()])
    undo(owner, uuid.UUID(change["id"]), UndoRequest(expected_version=1, idempotency_key="undo-purge"))
    own_file = add_file(owner, tmp_path, settings)
    other_file = add_file(another_home, tmp_path, settings)
    make_invite(owner)
    hook = Webhook.objects.create(household=owner.household, created_by=owner)
    WebhookDelivery.objects.create(household=owner.household, webhook=hook, event_key="delivery")
    expired(owner)
    assert purge_deleted_households() == 1
    assert not Household.objects.filter(pk=owner.household_id).exists()
    assert not Member.objects.filter(pk=owner.pk).exists()
    assert not object_path(own_file.pk).exists()
    assert object_path(other_file.pk).read_bytes() == b"data"
    assert Household.objects.filter(pk=another_home.household_id).exists()
    assert purge_deleted_households() == 0
    assert get_user_model().objects.filter(pk=owner.user_id, is_active=True).exists()
    with pytest.raises(KernelError) as error:
        describe(owner)
    assert error.value.status == 404


def test_purge_never_removes_restorable_or_restored_households(owner, tmp_path, settings):
    file = add_file(owner, tmp_path, settings)
    delete_household(owner, proof(owner), owner.household.name)
    assert purge_household(owner.household_id, timezone.now()) is False
    restore_household(proof(owner), owner.household_id)
    assert purge_household(owner.household_id, timezone.now() + RETENTION) is False
    assert object_path(file.pk).exists()


@pytest.mark.parametrize("failure", ["filesystem", "database"])
def test_purge_failure_retains_expired_household_and_retry_completes(
    owner, tmp_path, settings, monkeypatch, failure
):
    file = add_file(owner, tmp_path, settings)
    expired(owner)
    with monkeypatch.context() as patch:
        if failure == "filesystem":

            def broken_unlink(*args, **kwargs):
                raise PermissionError("internal path must not be logged")

            patch.setattr(type(object_path(file.pk)), "unlink", broken_unlink)
        else:

            def broken_delete(*args, **kwargs):
                raise DatabaseError("private driver detail")

            patch.setattr(Household, "delete", broken_delete)
        assert purge_deleted_households() == 0
    assert Household.objects.filter(pk=owner.household_id).exists()
    assert FileObject.objects.filter(pk=file.pk).exists()
    assert purge_deleted_households() == 1
    assert not object_path(file.pk).exists()
