"""Account, household membership and credential lifecycle at the HTTP boundary."""

import hashlib
import secrets
from datetime import timedelta
from typing import Literal
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django_bolt import Request
from pydantic import Field, model_validator

from household_sdk.contracts import Contract

from .cloud import forget_member
from .kernel import fail, transaction_actor
from .localization import (
    HomeChoices,
    client_config,
    household_defaults,
    preferences_for,
    resolve_locale,
    validate_currency,
    validate_locale,
    validate_timezone,
)
from .models import APIToken, DeviceSession, Household, HouseholdInvite, Member, UserPreference

Role = Literal["owner", "adult", "member", "viewer"]
InviteRole = Literal["adult", "member", "viewer"]


def key_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def session_digest(request):
    return key_hash(request.session.session_key) if request.session.session_key else None


def user_for(request):
    if request.META.get("HTTP_AUTHORIZATION"):
        from .telegram_auth import bearer_user

        return bearer_user(request)
    user = request.user
    if not user or not user.is_authenticated or not user.is_active:
        fail("unauthorized", "Sign in to continue", 401)
    # Long-running requests may retain a User instance from before account deletion.
    if not get_user_model().objects.filter(pk=user.pk, is_active=True).exists():
        fail("unauthorized", "Sign in to continue", 401)
    digest = session_digest(request)
    if digest:
        device = DeviceSession.objects.filter(key_hash=digest, user=user).first()
        if device and device.revoked_at:
            request.session.flush()
            fail("unauthorized", "This device session has been revoked", 401)
        if device and device.last_seen < timezone.now() - timedelta(minutes=5):
            DeviceSession.objects.filter(pk=device.pk).update(last_seen=timezone.now())
    return user


def remember_session(request, user, previous_digest=None):
    from .telegram_auth import ChannelSession

    if isinstance(request.session, ChannelSession):
        if session_digest(request):
            DeviceSession.objects.filter(
                key_hash=session_digest(request), user=user, channel="telegram"
            ).update(auth_hash=user.get_session_auth_hash())
        request.session.save()
        return
    # An ordinary device-list read must not overwrite a household switch that
    # committed after this request loaded its session snapshot.
    if request.session.modified or not request.session.session_key:
        request.session.save()
    digest = session_digest(request)
    if previous_digest and previous_digest != digest:
        DeviceSession.objects.filter(key_hash=previous_digest, user=user).update(revoked_at=timezone.now())
    if digest:
        agent = request.META.get("HTTP_USER_AGENT", "Unknown device")
        DeviceSession.objects.get_or_create(
            key_hash=digest, defaults={"user": user, "label": agent[:160] or "Unknown device"}
        )


@transaction.atomic
def revoke_device_sessions(user, devices, *, preserve_key_hash=""):
    """Session keys stay in Django's session table; account metadata stores digests only."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    launches = list(
        devices.filter(channel="telegram").exclude(launch_hash="").values_list("launch_hash", flat=True)
    )
    if launches:
        from django.db.models import Q

        devices = DeviceSession.objects.filter(user=user).filter(
            Q(pk__in=devices.values("pk")) | Q(launch_hash__in=launches)
        )
    if preserve_key_hash:
        devices = devices.exclude(key_hash=preserve_key_hash)
    digests = set(devices.values_list("key_hash", flat=True))
    devices.update(revoked_at=timezone.now())
    # This uncommon security operation scans indexed live session keys, without decoding
    # or exposing unrelated session payloads. Matching digests cannot cross user records.
    pending = []
    for session_key in (
        Session.objects.filter(expire_date__gt=timezone.now())
        .values_list("session_key", flat=True)
        .iterator(chunk_size=500)
    ):
        if key_hash(session_key) in digests:
            pending.append(session_key)
    if pending:
        Session.objects.filter(session_key__in=pending).delete()


def account_snapshot(request):
    from .lifecycle import deleted_households
    from .telegram_auth import telegram_snapshot

    user = user_for(request)
    memberships = list(
        Member.objects.filter(user=user, is_active=True, household__deleted_at__isnull=True)
        .select_related("household")
        .order_by("id")
    )
    active = str(request.session.get("active_household_id", ""))
    if not any(str(m.household_id) == active for m in memberships):
        active = str(memberships[0].household_id) if memberships else None
        request.session["active_household_id"] = active
    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "name": user.first_name or user.username,
            "has_password": user.has_usable_password(),
            "operator": user.is_staff,
        },
        "households": [
            {"id": str(m.household_id), "name": m.household.name, "role": m.role, "member_id": m.id}
            for m in memberships
        ],
        "active_household_id": active,
        "deleted_households": deleted_households(user),
        "telegram": telegram_snapshot(user),
        "config": client_config(request),
        "preferences": preferences_for(user),
        "resolved_locale": resolve_locale(
            next((m for m in memberships if str(m.household_id) == active), None), request=request
        ),
    }


def require_owner(actor):
    if actor.role != "owner":
        fail("forbidden", "Only household owners can manage this setting", 403)


def create_household(user, name, basics=None):
    with transaction.atomic():
        if not get_user_model().objects.select_for_update().filter(pk=user.pk, is_active=True).exists():
            fail("unauthorized", "Sign in to continue", 401)
        if Member.objects.filter(user=user, is_active=True).count() >= 50:
            fail("household_limit", "An account can belong to at most 50 households", 409)
        home = Household.objects.create(name=name, **(basics or household_defaults()))
        return Member.objects.create(user=user, household=home, role="owner")


def invite_snapshot(invite):
    return {
        "id": str(invite.id),
        "role": invite.role,
        "created_at": invite.created_at.isoformat(),
        "expires_at": invite.expires_at.isoformat(),
        "revoked_at": invite.revoked_at.isoformat() if invite.revoked_at else None,
        "accepted_at": invite.accepted_at.isoformat() if invite.accepted_at else None,
    }


@transaction.atomic
def accept_invite(user, token):
    # Serialize account-level membership limits across invites from different homes.
    if not get_user_model().objects.select_for_update().filter(pk=user.pk, is_active=True).exists():
        fail("unauthorized", "Sign in to continue", 401)
    digest = key_hash(token)
    initial = HouseholdInvite.objects.filter(key_hash=digest).first()
    if not initial:
        fail("invalid_invite", "This invitation is invalid, expired, or already used", 400)
    home = Household.objects.select_for_update().get(pk=initial.household_id)
    invite = HouseholdInvite.objects.select_for_update().get(pk=initial.pk)
    valid_issuer = Member.objects.filter(
        pk=invite.created_by_id, household=home, role="owner", is_active=True, user__is_active=True
    ).exists()
    if (
        home.deleted_at
        or invite.revoked_at
        or invite.accepted_at
        or invite.expires_at <= timezone.now()
        or not valid_issuer
    ):
        fail("invalid_invite", "This invitation is invalid, expired, or already used", 400)
    if Member.objects.filter(household=home, is_active=True).count() >= 50:
        fail("member_limit", "A household can have at most 50 active members", 409)
    if Member.objects.filter(user=user, is_active=True).count() >= 50:
        fail("household_limit", "An account can belong to at most 50 households", 409)
    membership = Member.objects.filter(user=user, household=home).first()
    if membership and membership.is_active:
        fail("already_member", "You already belong to this household", 409)
    if membership:
        membership.is_active, membership.role = True, invite.role
        membership.save(update_fields=["is_active", "role"])
    else:
        membership = Member.objects.create(user=user, household=home, role=invite.role)
    invite.accepted_at, invite.accepted_by = timezone.now(), user
    invite.save(update_fields=["accepted_at", "accepted_by"])
    return membership


class HouseholdInput(HomeChoices):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")


class SwitchInput(Contract):
    household_id: UUID


class MembershipInput(Contract):
    role: Role
    is_active: bool


class InviteInput(Contract):
    role: InviteRole = "member"


class AcceptInviteInput(Contract):
    token: str = Field(min_length=32, max_length=200)


class PasswordInput(Contract):
    current_password: str = Field(default="", max_length=200)
    confirmation_token: str = Field(default="", max_length=200)
    new_password: str = Field(min_length=12, max_length=200)


class TokenInput(Contract):
    label: str = Field(min_length=1, max_length=80, pattern=r"\S")
    scopes: list[Literal["read", "write"]] = Field(min_length=1, max_length=2)
    expires_days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def unique_scopes(self):
        if len(self.scopes) != len(set(self.scopes)):
            raise ValueError("Scopes must be unique")
        return self


class PreferenceInput(Contract):
    locale: str | None = Field(default=None, max_length=12)
    theme_scheme: Literal["inherit", "light", "dark", "auto"] | None = None


class SettingsInput(HouseholdInput):
    locale: str | None = Field(default=None, max_length=12)
    timezone: str | None = Field(default=None, max_length=64)
    currency: str | None = Field(default=None, max_length=3)
    cloud_enabled: bool
    cloud_records_enabled: bool = False
    outside_assistants: bool | None = None
    ai_provider: str = Field(default="inherit", min_length=1, max_length=20)
    ai_model: str = Field(default="", max_length=120)


def token_snapshot(token):
    return {
        "id": str(token.id),
        "label": token.label,
        "prefix": token.prefix,
        "scopes": token.scopes,
        # An assistant that signed in renews its own access until this date.
        "assistant": bool(token.client_name),
        "expires_at": (token.renew_until or token.expires_at).isoformat(),
        "created_at": token.created_at.isoformat(),
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
    }


def settings_snapshot(home):
    return {
        "name": home.name,
        "cloud_enabled": home.cloud_enabled,
        "cloud_records_enabled": home.cloud_records_enabled,
        "outside_assistants": home.outside_assistants,
        "ai_provider": home.ai_provider,
        "ai_model": home.ai_model,
        "locale": home.locale,
        "timezone": home.timezone,
        "currency": home.currency,
    }


def register_account_routes(api, db_endpoint):
    from .api import actor_for

    @api.get("/api/account")
    @db_endpoint
    def account(request: Request):
        return account_snapshot(request)

    @api.post("/api/households")
    @db_endpoint
    def household_create(request: Request):
        data = HouseholdInput.model_validate_json(request.body)
        actor = create_household(user_for(request), data.name.strip(), data.basics())
        request.session["active_household_id"] = str(actor.household_id)
        return account_snapshot(request)

    @api.post("/api/households/switch")
    @db_endpoint
    def household_switch(request: Request):
        data = SwitchInput.model_validate_json(request.body)
        if not Member.objects.filter(
            user=user_for(request),
            household_id=data.household_id,
            is_active=True,
            household__deleted_at__isnull=True,
        ).exists():
            fail("not_found", "Household not found", 404)
        request.session["active_household_id"] = str(data.household_id)
        return account_snapshot(request)

    @api.get("/api/household/members")
    @db_endpoint
    @transaction.atomic
    def members(request: Request):
        _, actor = transaction_actor(actor_for(request))
        return {
            "items": [
                {
                    "id": m.id,
                    "name": m.user.first_name or m.user.username,
                    "username": m.user.username,
                    "role": m.role,
                    "is_active": m.is_active,
                }
                for m in Member.objects.filter(household_id=actor.household_id)
                .select_related("user")
                .order_by("id")[:200]
            ]
        }

    @api.post("/api/household/members/{member_id}")
    @db_endpoint
    @transaction.atomic
    def member_update(request: Request, member_id: int):
        data = MembershipInput.model_validate_json(request.body)
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        member = Member.objects.filter(household=home, pk=member_id).first()
        if not member:
            fail("not_found", "Member not found", 404)
        if member.role == "owner" and member.is_active and (data.role != "owner" or not data.is_active):
            if (
                not Member.objects.filter(household=home, role="owner", is_active=True, user__is_active=True)
                .exclude(pk=member.pk)
                .exists()
            ):
                fail("last_owner", "A household must retain an active owner", 409)
        if data.is_active and not member.user.is_active:
            fail("inactive_user", "This account is disabled", 409)
        if (
            data.is_active
            and not member.is_active
            and Member.objects.filter(household=home, is_active=True).count() >= 50
        ):
            fail("member_limit", "A household can have at most 50 active members", 409)
        member.role, member.is_active = data.role, data.is_active
        member.save(update_fields=["role", "is_active"])
        # Removal permanently revokes existing credentials and invitations; rejoining
        # never silently brings old grants back to life.
        if not member.is_active:
            APIToken.objects.filter(member=member, revoked_at__isnull=True).update(revoked_at=timezone.now())
            forget_member(home.id, member_id=member.pk)
        if not member.is_active or member.role != "owner":
            HouseholdInvite.objects.filter(
                created_by=member, revoked_at__isnull=True, accepted_at__isnull=True
            ).update(revoked_at=timezone.now())
        return {"ok": True}

    @api.get("/api/household/invites")
    @db_endpoint
    @transaction.atomic
    def invites(request: Request):
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        return {
            "items": [
                invite_snapshot(i)
                for i in HouseholdInvite.objects.filter(household=home).order_by("-created_at")[:100]
            ]
        }

    @api.post("/api/household/invites")
    @db_endpoint
    @transaction.atomic
    def invite_create(request: Request):
        data = InviteInput.model_validate_json(request.body)
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        if (
            HouseholdInvite.objects.filter(
                household=home,
                revoked_at__isnull=True,
                accepted_at__isnull=True,
                expires_at__gt=timezone.now(),
            ).count()
            >= 25
        ):
            fail("invite_limit", "Revoke an outstanding invitation before creating another", 409)
        token = "hh_inv_" + secrets.token_urlsafe(32)
        invite = HouseholdInvite.objects.create(
            household=home,
            created_by=actor,
            key_hash=key_hash(token),
            role=data.role,
            expires_at=timezone.now() + timedelta(days=7),
        )
        return {**invite_snapshot(invite), "token": token}

    @api.post("/api/household/invites/{invite_id}/revoke")
    @db_endpoint
    @transaction.atomic
    def invite_revoke(request: Request, invite_id: UUID):
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        if not HouseholdInvite.objects.filter(household=home, pk=invite_id).update(revoked_at=timezone.now()):
            fail("not_found", "Invitation not found", 404)
        return {"ok": True}

    @api.post("/api/invites/accept")
    @db_endpoint
    def invite_accept(request: Request):
        data = AcceptInviteInput.model_validate_json(request.body)
        actor = accept_invite(user_for(request), data.token)
        request.session["active_household_id"] = str(actor.household_id)
        return account_snapshot(request)

    @api.get("/api/account/sessions")
    @db_endpoint
    def sessions(request: Request):
        user = user_for(request)
        remember_session(request, user)
        digest = session_digest(request)
        active_hashes = {
            key_hash(key)
            for key in Session.objects.filter(expire_date__gt=timezone.now())
            .values_list("session_key", flat=True)
            .iterator(chunk_size=500)
        }
        return {
            "items": [
                {
                    "id": str(d.id),
                    "label": d.label,
                    "created_at": d.created_at.isoformat(),
                    "last_seen": d.last_seen.isoformat(),
                    "current": d.key_hash == digest,
                    "channel": d.channel,
                    "expires_at": d.expires_at.isoformat() if d.expires_at else None,
                }
                for d in DeviceSession.objects.filter(user=user, revoked_at__isnull=True).order_by(
                    "-last_seen"
                )[:100]
                if d.key_hash in active_hashes
                or d.channel == "telegram"
                and d.expires_at
                and d.expires_at > timezone.now()
            ]
        }

    @api.post("/api/account/sessions/{device_id}/revoke")
    @db_endpoint
    def session_revoke(request: Request, device_id: UUID):
        user = user_for(request)
        devices = DeviceSession.objects.filter(pk=device_id, user=user)
        if not devices.exists():
            fail("not_found", "Device session not found", 404)
        revoke_device_sessions(user, devices)
        current = DeviceSession.objects.filter(
            user=user, key_hash=session_digest(request), revoked_at__isnull=False
        ).exists()
        if current:
            request.session.flush()
        return {"ok": True, "signed_out": current}

    @api.post("/api/account/password")
    @db_endpoint
    def password_change(request: Request):
        data = PasswordInput.model_validate_json(request.body)
        from .lifecycle import account_proof, locked_user

        proof = account_proof(request, data, "password_set")
        with transaction.atomic():
            user = locked_user(proof)
            try:
                validate_password(data.new_password, user)
            except DjangoValidationError as exc:
                fail("weak_password", " ".join(exc.messages))
            previous_digest = session_digest(request)
            user.set_password(data.new_password)
            user.save(update_fields=["password"])
            update_session_auth_hash(request, user)
            remember_session(request, user, previous_digest)
            revoke_device_sessions(
                user,
                DeviceSession.objects.filter(user=user, revoked_at__isnull=True).exclude(
                    key_hash=session_digest(request)
                ),
                preserve_key_hash=session_digest(request),
            )
        return {"ok": True}

    @api.get("/api/household/tokens")
    @db_endpoint
    @transaction.atomic
    def tokens(request: Request):
        _, actor = transaction_actor(actor_for(request))
        if actor.role not in ("owner", "adult"):
            fail("forbidden", "An adult membership is required to manage API tokens", 403)
        return {
            "items": [
                token_snapshot(t) for t in APIToken.objects.filter(member=actor).order_by("-created_at")[:100]
            ]
        }

    @api.post("/api/household/tokens")
    @db_endpoint
    @transaction.atomic
    def token_create(request: Request):
        data = TokenInput.model_validate_json(request.body)
        _, actor = transaction_actor(actor_for(request))
        if actor.role not in ("owner", "adult"):
            fail("forbidden", "An adult membership is required to create API tokens", 403)
        if (
            APIToken.objects.filter(
                member=actor, revoked_at__isnull=True, expires_at__gt=timezone.now()
            ).count()
            >= 20
        ):
            fail("token_limit", "Revoke an existing token before creating another", 409)
        value = "hh_" + secrets.token_urlsafe(32)
        token = APIToken.objects.create(
            member=actor,
            label=data.label.strip(),
            scopes=sorted(data.scopes),
            key_hash=key_hash(value),
            prefix=value[:11],
            expires_at=timezone.now() + timedelta(days=data.expires_days),
        )
        return {**token_snapshot(token), "token": value}

    @api.post("/api/household/tokens/{token_id}/revoke")
    @db_endpoint
    @transaction.atomic
    def token_revoke(request: Request, token_id: UUID):
        _, actor = transaction_actor(actor_for(request))
        if not APIToken.objects.filter(member=actor, pk=token_id).update(revoked_at=timezone.now()):
            fail("not_found", "Token not found", 404)
        return {"ok": True}

    @api.get("/api/household/settings")
    @db_endpoint
    @transaction.atomic
    def household_settings(request: Request):
        home, _ = transaction_actor(actor_for(request))
        return settings_snapshot(home)

    @api.post("/api/household/settings")
    @db_endpoint
    @transaction.atomic
    def household_settings_update(request: Request):
        from .agent import validate_provider_selection

        data = SettingsInput.model_validate_json(request.body)
        home, actor = transaction_actor(actor_for(request))
        require_owner(actor)
        validate_provider_selection(data.ai_provider, data.ai_model)
        if data.cloud_enabled and not settings.AI_ALLOW_CLOUD:
            fail("cloud_disabled", "Cloud AI is disabled by the installation operator", 403)
        home.name, home.cloud_enabled = data.name.strip(), data.cloud_enabled
        home.cloud_records_enabled = data.cloud_enabled and data.cloud_records_enabled
        home.ai_provider, home.ai_model = data.ai_provider, data.ai_model
        if data.outside_assistants is not None:
            home.outside_assistants = data.outside_assistants
            if not data.outside_assistants:
                # Allowing it again later must not bring old connections back.
                APIToken.objects.filter(member__household=home, revoked_at=None).exclude(
                    client_name=""
                ).update(revoked_at=timezone.now())
        if data.locale is not None:
            home.locale = validate_locale(data.locale)
        if data.timezone is not None:
            home.timezone = validate_timezone(data.timezone)
        if data.currency is not None:
            home.currency = validate_currency(data.currency)
        home.save(
            update_fields=[
                "name",
                "cloud_enabled",
                "cloud_records_enabled",
                "outside_assistants",
                "ai_provider",
                "ai_model",
                "locale",
                "timezone",
                "currency",
            ]
        )
        return settings_snapshot(home)

    @api.get("/api/account/preferences")
    @db_endpoint
    def preferences(request: Request):
        user = user_for(request)
        account = account_snapshot(request)
        return {**preferences_for(user), "resolved_locale": account["resolved_locale"]}

    @api.post("/api/account/preferences")
    @db_endpoint
    def preferences_update(request: Request):
        user = user_for(request)
        data = PreferenceInput.model_validate_json(request.body)
        updates = {}
        if data.locale is not None:
            updates["locale"] = validate_locale(data.locale, inherit=True)
        if data.theme_scheme is not None:
            updates["theme_scheme"] = data.theme_scheme
        if updates:
            UserPreference.objects.update_or_create(user=user, defaults=updates)
        return {**preferences_for(user), "resolved_locale": account_snapshot(request)["resolved_locale"]}
