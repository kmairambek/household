"""Explicit account erasure, permission-filtered export, and household retention.

Account identity locks precede sorted household locks, as in account onboarding.
Expired household purges are the only maintenance path allowed into deleted tenants.
"""

import hmac
import json
import math
import tempfile
import uuid
import zipfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from django_bolt import Request
from django_bolt.responses import StreamingResponse
from pydantic import Field

from household_sdk.contracts import Contract

from .accounts import (
    account_snapshot,
    require_owner,
    revoke_device_sessions,
    user_for,
)
from .attachment_models import FileObject, FileUpload
from .auth_security import clear_budget, password_budget
from .cloud import forget_member, sent_by, shown
from .integration_models import Webhook, WebhookDelivery
from .kernel import describe, fail, get_resource, receipt, transaction_actor
from .models import (
    AgentTurn,
    APIToken,
    ChangeSet,
    DeviceSession,
    Household,
    HouseholdInvite,
    Member,
    NotificationDelivery,
    Passkey,
    PasskeyChallenge,
    Resource,
    TelegramChat,
    UserPreference,
)
from .observability import log_event
from .queries import entry_batches
from .storage import incoming_path, remove_file

RETENTION = timedelta(days=7)
EXPORT_INTERVAL = timedelta(minutes=10)
EXPORT_MAX_BYTES = 256 * 1024 * 1024


class AccountProof(Contract):
    current_password: str = Field(default="", max_length=200)
    confirmation_token: str = Field(default="", max_length=200)


class DeleteHouseholdInput(AccountProof):
    name: str = Field(min_length=1, max_length=100)


class RestoreHouseholdInput(AccountProof):
    household_id: uuid.UUID


def prove_passwordless_control(request, user, purpose, token, household_id=None):
    from .telegram_api import consume_confirmation

    consume_confirmation(request, user, purpose, token, household_id=household_id)


def account_proof(request, data, purpose, household_id=None):
    user = user_for(request)
    budget = password_budget(request, user)
    user.refresh_from_db()
    if not user.is_active:
        fail("unauthorized", "Sign in to continue", 401)
    if user.has_usable_password():
        if not user.check_password(data.current_password):
            fail("invalid_password", "Current password is incorrect", 400)
    else:
        prove_passwordless_control(request, user, purpose, data.confirmation_token, household_id)
    clear_budget(budget)
    return user.pk, user.password


def locked_user(proof):
    user = get_user_model().objects.select_for_update().filter(pk=proof[0], is_active=True).first()
    if not user:
        fail("unauthorized", "Sign in to continue", 401)
    if not hmac.compare_digest(user.password, proof[1]):
        fail("credentials_changed", "Your credentials changed. Confirm this action again.", 409)
    return user


def deleted_households(user):
    return [
        {
            "id": str(member.household_id),
            "name": member.household.name,
            "role": member.role,
            "member_id": member.pk,
            "deleted_at": member.household.deleted_at.isoformat(),
            "purge_at": (member.household.deleted_at + RETENTION).isoformat(),
        }
        for member in Member.objects.filter(
            user=user,
            is_active=True,
            role="owner",
            household__deleted_at__gt=timezone.now() - RETENTION,
        )
        .select_related("household")
        .order_by("household__deleted_at")
    ]


def revoke_household_grants(home, now):
    APIToken.objects.filter(member__household=home, revoked_at__isnull=True).update(revoked_at=now)
    HouseholdInvite.objects.filter(household=home, revoked_at__isnull=True).update(revoked_at=now)
    forget_member(home.pk)
    Webhook.objects.filter(household=home).update(enabled=False)
    WebhookDelivery.objects.filter(household=home, status__in=["pending", "retry", "sending"]).update(
        status="cancelled", last_error="household_deleted"
    )
    TelegramChat.objects.filter(household=home, revoked_at=None).update(revoked_at=now)
    NotificationDelivery.objects.filter(household=home, status__in=["pending", "retry", "sending"]).update(
        status="cancelled", payload_encrypted="", last_error="household_deleted"
    )


@transaction.atomic
def delete_household(actor, proof, name):
    user = locked_user(proof)
    if actor.user_id != user.pk:
        fail("forbidden", "Account confirmation does not match this membership", 403)
    home, actor = transaction_actor(actor)
    require_owner(actor)
    if not hmac.compare_digest(home.name.encode(), name.encode()):
        fail("household_name_mismatch", "Type the household name exactly to confirm deletion", 400)
    home.deleted_at = timezone.now()
    home.save(update_fields=["deleted_at"])
    revoke_household_grants(home, home.deleted_at)
    return {
        "ok": True,
        "household_id": str(home.pk),
        "deleted_at": home.deleted_at.isoformat(),
        "purge_at": (home.deleted_at + RETENTION).isoformat(),
    }


@transaction.atomic
def restore_household(proof, household_id):
    user = locked_user(proof)
    home = Household.objects.select_for_update().filter(pk=household_id).first()
    if (
        not home
        or not Member.objects.filter(user=user, household=home, role="owner", is_active=True).exists()
    ):
        fail("not_found", "Household not found", 404)
    if home.deleted_at is not None:
        if home.deleted_at + RETENTION <= timezone.now():
            fail("restore_expired", "The household restore period has ended", 410)
        home.deleted_at = None
        home.save(update_fields=["deleted_at"])
    return home


def revoke_linked_identities(user):
    from .telegram_lifecycle import revoke_telegram

    revoke_telegram(user)


@transaction.atomic
def delete_account(proof):
    user = locked_user(proof)
    # Onboarding also locks this user, so no new membership can appear between
    # the enumeration and deactivation. Sorted locks avoid two-owner deadlocks.
    homes = list(Household.objects.select_for_update().filter(member__user=user).order_by("pk"))
    for home in homes:
        membership = Member.objects.get(user=user, household=home)
        if (
            membership.is_active
            and membership.role == "owner"
            and not Member.objects.filter(household=home, is_active=True, role="owner", user__is_active=True)
            .exclude(user=user)
            .exists()
        ):
            fail(
                "last_owner",
                "Transfer household ownership before deleting your account",
                409,
                {"household_id": str(home.pk)},
            )
    now = timezone.now()
    revoke_device_sessions(user, DeviceSession.objects.filter(user=user))
    APIToken.objects.filter(member__user=user, revoked_at__isnull=True).update(revoked_at=now)
    HouseholdInvite.objects.filter(created_by__user=user, revoked_at__isnull=True).update(revoked_at=now)
    Passkey.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    PasskeyChallenge.objects.filter(user=user).delete()
    revoke_linked_identities(user)
    for home in homes:
        forget_member(home.pk, member__user=user)
    Member.objects.filter(user=user).update(is_active=False)
    UserPreference.objects.filter(user=user).delete()
    user.username = "deleted-" + str(uuid.uuid4())
    user.first_name = user.last_name = user.email = ""
    user.is_active = user.is_staff = user.is_superuser = False
    user.last_login = None
    user.set_unusable_password()
    user.save(
        update_fields=[
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "is_staff",
            "is_superuser",
            "last_login",
            "password",
        ]
    )


@transaction.atomic
def reserve_export(user):
    current = get_user_model().objects.select_for_update().filter(pk=user.pk, is_active=True).first()
    if not current:
        fail("unauthorized", "Sign in to continue", 401)
    preference, _ = UserPreference.objects.get_or_create(user=user)
    now = timezone.now()
    if preference.last_export_at and preference.last_export_at + EXPORT_INTERVAL > now:
        retry = math.ceil((preference.last_export_at + EXPORT_INTERVAL - now).total_seconds())
        fail("rate_limited", "An account export is available every ten minutes", 429, {"retry_after": retry})
    preference.last_export_at = now
    preference.save(update_fields=["last_export_at"])


def export_documents(actor):
    """Stream bounded JSON sections under the household authorization lock."""
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    state = describe(actor)
    yield '{"state":'
    yield from encoder.iterencode(state)
    yield ',"records":{'
    first = True
    for item in state["resources"]:
        if item["kind"] != "type":
            continue
        if not first:
            yield ","
        first = False
        yield from encoder.iterencode(item["key"])
        yield ":"
        yield '{"rows":['
        total = 0
        for batch in entry_batches(actor, get_resource(actor, "type", item["key"])):
            for row in batch:
                if total:
                    yield ","
                total += 1
                yield from encoder.iterencode(row)
        yield f'],"total":{total}}}'
    yield '},"receipts":['
    for index, change in enumerate(
        ChangeSet.objects.filter(household_id=actor.household_id, actor=actor)
        .order_by("version")
        .iterator(chunk_size=100)
    ):
        if index:
            yield ","
        yield from encoder.iterencode(receipt(change, actor))
    yield '],"assistant_replies":['
    for index, turn in enumerate(
        AgentTurn.objects.filter(
            household_id=actor.household_id,
            actor=actor,
            status="completed",
            result___permission_role=actor.role,
        )
        .order_by("created_at")
        .iterator(chunk_size=100)
    ):
        if index:
            yield ","
        yield from encoder.iterencode(
            {
                "key": turn.key,
                "created_at": turn.created_at.isoformat(),
                "message": turn.result.get("message", ""),
                "change": turn.result.get("change"),
                "provider": turn.result.get("provider", ""),
                "model": turn.result.get("model", ""),
            }
        )
    yield '],"sent_to_providers":['
    for index, row in enumerate(sent_by(actor).iterator(chunk_size=20)):
        if index:
            yield ","
        yield from encoder.iterencode(shown(row))
    yield "]}"


def build_export(user):
    reserve_export(user)
    output = tempfile.SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    total = 0
    try:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            # One home at a time: RLS scope and current role are re-established
            # under that home's lock; no stale cross-household cache is exported.
            for member_id in (
                Member.objects.filter(user=user, is_active=True, household__deleted_at__isnull=True)
                .order_by("household_id")
                .values_list("pk", flat=True)
            ):
                with transaction.atomic():
                    actor = Member.objects.get(pk=member_id)
                    _, actor = transaction_actor(actor)
                    with archive.open(f"household-{actor.household_id}.json", "w") as item:
                        for section in export_documents(actor):
                            data = section.encode()
                            total += len(data)
                            if total > EXPORT_MAX_BYTES:
                                fail(
                                    "export_limit",
                                    "The account export exceeds the installation size limit",
                                    422,
                                )
                            item.write(data)
            archive.writestr(
                "account.json",
                json.dumps(
                    {
                        "id": user.pk,
                        "username": user.username,
                        "name": user.first_name,
                        "created_at": user.date_joined.isoformat(),
                        "exported_at": timezone.now().isoformat(),
                    }
                ),
            )
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def export_chunks(output):
    try:
        while chunk := output.read(64 * 1024):
            yield chunk
    finally:
        output.close()


@transaction.atomic
def purge_household(household_id, now):
    home = Household.objects.select_for_update().filter(pk=household_id).first()
    if home is None or home.deleted_at is None or home.deleted_at + RETENTION > now:
        return False
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home.pk)])
            # The backup holds SHARE across its database snapshot and file tar.
            # Acquire its conflicting lock before touching referenced bytes.
            cursor.execute("LOCK TABLE household_fileobject IN ROW EXCLUSIVE MODE")
    for file_id in FileObject.objects.filter(household=home).values_list("pk", flat=True).iterator():
        remove_file(file_id)
    for upload_id in FileUpload.objects.filter(household=home).values_list("pk", flat=True):
        incoming_path(upload_id).unlink(missing_ok=True)
    # Past the restore deadline, missing bytes are safe to retry after a DB or
    # filesystem failure. Keeping the home until success makes cleanup resumable.
    FileObject.objects.filter(household=home).delete()
    FileUpload.objects.filter(household=home).delete()
    Resource.objects.filter(household=home).delete()
    ChangeSet.objects.filter(household=home).update(undo_of=None)
    ChangeSet.objects.filter(household=home).delete()
    Webhook.objects.filter(household=home).delete()
    TelegramChat.objects.filter(household=home).delete()
    HouseholdInvite.objects.filter(household=home).delete()
    home.delete()
    return True


def purge_deleted_households(limit=20):
    now, count = timezone.now(), 0
    ids = list(
        Household.objects.filter(deleted_at__lte=now - RETENTION)
        .order_by("deleted_at")
        .values_list("pk", flat=True)[:limit]
    )
    for household_id in ids:
        try:
            count += purge_household(household_id, now)
        except Exception:
            # Identifiers and a fixed event only: never paths, names or content.
            log_event(
                "household_purge_failed",
                household=str(household_id),
                source="worker",
                status=500,
            )
    return count


def register_lifecycle_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/account/export")
    @db_endpoint
    def export(request: Request):
        output = build_export(user_for(request))
        return StreamingResponse(
            export_chunks(output),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="household-account-export.zip"',
                "Cache-Control": "no-store",
            },
        )

    @api.post("/api/account/delete")
    @db_endpoint
    def account_delete(request: Request):
        data = AccountProof.model_validate_json(request.body)
        delete_account(account_proof(request, data, "account_delete"))
        request.session.flush()
        return {"ok": True, "signed_out": True}

    @api.post("/api/household/delete")
    @db_endpoint
    def household_delete(request: Request):
        data = DeleteHouseholdInput.model_validate_json(request.body)
        actor = actor_for(request)
        return delete_household(
            actor, account_proof(request, data, "household_delete", actor.household_id), data.name
        )

    @api.post("/api/household/restore")
    @db_endpoint
    def household_restore(request: Request):
        data = RestoreHouseholdInput.model_validate_json(request.body)
        home = restore_household(
            account_proof(request, data, "household_restore", data.household_id), data.household_id
        )
        request.session["active_household_id"] = str(home.pk)
        return account_snapshot(request)
