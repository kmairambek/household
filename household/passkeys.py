"""WebAuthn passkeys: server-bound, one-use challenges and verified public keys."""

import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from django_bolt import Request
from pydantic import Field
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from household_sdk.contracts import Contract

from .accounts import session_digest, user_for
from .auth_security import budget_key, clear_budget, password_budget, reserve_budget
from .kernel import fail
from .models import Passkey, PasskeyChallenge, UserPreference


def enabled():
    if not settings.WEBAUTHN_ENABLED:
        fail("passkeys_disabled", "Passkeys are disabled on this installation", 503)


def password_proof(user):
    return hmac.new(settings.SECRET_KEY.encode(), user.password.encode(), hashlib.sha256).hexdigest()


def prove_account(request, password):
    user = user_for(request)
    budget = password_budget(request, user)
    if not user.check_password(password):
        fail("invalid_password", "Current password is incorrect", 400)
    clear_budget(budget)
    return user


def create_challenge(request, purpose, user, challenge, label=""):
    if not request.session.session_key:
        request.session.save()
    # Expired ceremonies contain no credential secrets and can be removed eagerly.
    PasskeyChallenge.objects.filter(expires_at__lt=timezone.now() - timedelta(days=1)).delete()
    PasskeyChallenge.objects.filter(
        session_hash=session_digest(request), purpose=purpose, used_at__isnull=True
    ).update(used_at=timezone.now())
    return PasskeyChallenge.objects.create(
        user=user,
        purpose=purpose,
        challenge=challenge,
        session_hash=session_digest(request),
        password_proof=password_proof(user) if user else "",
        label=label,
        expires_at=timezone.now() + timedelta(minutes=5),
    )


def claim_challenge(request, challenge_id, purpose, user=None):
    # Consume before cryptographic verification in a separate committed transaction.
    # Invalid responses cannot roll back this marker and replay the same ceremony.
    with transaction.atomic():
        row = PasskeyChallenge.objects.select_for_update().filter(pk=challenge_id).first()
        valid = row and row.purpose == purpose and not row.used_at and row.expires_at > timezone.now()
        valid = valid and row.session_hash == session_digest(request)
        valid = valid and (purpose != "register" or row.user_id == user.pk)
        if valid:
            row.used_at = timezone.now()
            row.save(update_fields=["used_at"])
    if not valid:
        fail("passkey_challenge", "This passkey request expired or was already used. Start again.", 400)
    return row


def credential_bytes(credential):
    try:
        value = base64url_to_bytes(credential["id"])
        if not 1 <= len(value) <= 1024:
            raise ValueError("Credential size")
        return value
    except Exception:
        fail("invalid_passkey", "The passkey response could not be verified", 400)


def passkey_json(row):
    return {
        "id": str(row.id),
        "label": row.label,
        "created_at": row.created_at.isoformat(),
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }


class EnrollmentInput(Contract):
    label: str = Field(min_length=1, max_length=80, pattern=r"\S")
    current_password: str = Field(min_length=1, max_length=200)


class ProofInput(Contract):
    current_password: str = Field(min_length=1, max_length=200)


class LoginOptionsInput(Contract):
    username: str = Field(min_length=1, max_length=150)


class VerifyInput(Contract):
    challenge_id: UUID
    credential: dict


def enrollment_options(request, data):
    enabled()
    user = prove_account(request, data.current_password)
    keys = Passkey.objects.filter(user=user, revoked_at__isnull=True, rp_id=settings.WEBAUTHN_RP_ID)
    if keys.count() >= 20:
        fail("passkey_limit", "Revoke an existing passkey before adding another", 409)
    preference, _ = UserPreference.objects.get_or_create(user=user)
    options = generate_registration_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        rp_name=settings.WEBAUTHN_RP_NAME,
        user_id=preference.passkey_user_handle.bytes,
        user_name=user.username,
        user_display_name=user.first_name or user.username,
        timeout=120000,
        exclude_credentials=[PublicKeyCredentialDescriptor(id=bytes(key.credential_id)) for key in keys],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    row = create_challenge(request, "register", user, options.challenge, data.label.strip())
    return {"challenge_id": str(row.id), "options": json.loads(options_to_json(options))}


def enrollment_verify(request, data):
    enabled()
    user = user_for(request)
    row = claim_challenge(request, data.challenge_id, "register", user)
    credential_bytes(data.credential)
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=user.pk)
        if not user.is_active or not hmac.compare_digest(row.password_proof, password_proof(user)):
            fail("access_changed", "Account access changed. Start passkey enrollment again.", 409)
        if Passkey.objects.filter(user=user, revoked_at__isnull=True).count() >= 20:
            fail("passkey_limit", "Revoke an existing passkey before adding another", 409)
        try:
            result = verify_registration_response(
                credential=data.credential,
                expected_challenge=bytes(row.challenge),
                expected_rp_id=settings.WEBAUTHN_RP_ID,
                expected_origin=settings.WEBAUTHN_ORIGINS,
                require_user_verification=True,
            )
        except Exception:
            fail("invalid_passkey", "The passkey response could not be verified", 400)
        if len(result.credential_id) > 1024 or len(result.credential_public_key) > 4096:
            fail("invalid_passkey", "The passkey response could not be verified", 400)
        transports = data.credential.get("response", {}).get("transports", [])
        transports = (
            [v for v in transports if v in {"usb", "nfc", "ble", "internal", "hybrid"}][:5]
            if isinstance(transports, list)
            else []
        )
        try:
            Passkey.objects.create(
                user=user,
                label=row.label,
                credential_id=result.credential_id,
                public_key=result.credential_public_key,
                sign_count=result.sign_count,
                rp_id=settings.WEBAUTHN_RP_ID,
                device_type=result.credential_device_type.value,
                backed_up=result.credential_backed_up,
                transports=transports,
            )
        except IntegrityError:
            fail("passkey_exists", "This passkey is already registered", 409)
    return {"ok": True}


def authentication_options(request, data):
    enabled()
    reserve_budget(budget_key(request, "passkey-options"), free_attempts=10)
    user = get_user_model().objects.filter(username=data.username, is_active=True).first()
    keys = (
        list(Passkey.objects.filter(user=user, revoked_at__isnull=True, rp_id=settings.WEBAUTHN_RP_ID))
        if user
        else []
    )
    # Unknown usernames follow the same ceremony response; a random descriptor is
    # never accepted as an account credential in the verification step.
    credentials = [PublicKeyCredentialDescriptor(id=bytes(key.credential_id)) for key in keys]
    if not credentials:
        credentials = [PublicKeyCredentialDescriptor(id=secrets.token_bytes(32))]
    options = generate_authentication_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        allow_credentials=credentials,
        user_verification=UserVerificationRequirement.REQUIRED,
        timeout=120000,
    )
    row = create_challenge(request, "authenticate", user, options.challenge)
    return {"challenge_id": str(row.id), "options": json.loads(options_to_json(options))}


def authentication_verify(request, data):
    enabled()
    reserve_budget(budget_key(request, "passkey-verify"), free_attempts=10)
    row = claim_challenge(request, data.challenge_id, "authenticate")
    raw_id = credential_bytes(data.credential)
    with transaction.atomic():
        # Same user-before-credential ordering as revocation/enrollment. No stale
        # counter or revoked key can win a concurrent authentication ceremony.
        user = get_user_model().objects.select_for_update().filter(pk=row.user_id, is_active=True).first()
        key = (
            Passkey.objects.select_for_update()
            .filter(user=user, credential_id=raw_id, rp_id=settings.WEBAUTHN_RP_ID, revoked_at__isnull=True)
            .first()
            if user
            else None
        )
        if not user or not key or not hmac.compare_digest(row.password_proof, password_proof(user)):
            fail("invalid_credentials", "The passkey could not sign in to this account", 401)
        try:
            handle = data.credential.get("response", {}).get("userHandle")
            expected_handle = UserPreference.objects.get(user=user).passkey_user_handle.bytes
            if handle is not None and base64url_to_bytes(handle) != expected_handle:
                raise ValueError("Wrong account handle")
            result = verify_authentication_response(
                credential=data.credential,
                expected_challenge=bytes(row.challenge),
                expected_rp_id=settings.WEBAUTHN_RP_ID,
                expected_origin=settings.WEBAUTHN_ORIGINS,
                credential_public_key=bytes(key.public_key),
                credential_current_sign_count=key.sign_count,
                require_user_verification=True,
            )
        except Exception:
            fail("invalid_credentials", "The passkey could not sign in to this account", 401)
        key.sign_count, key.last_used_at, key.backed_up = (
            result.new_sign_count,
            timezone.now(),
            result.credential_backed_up,
        )
        key.save(update_fields=["sign_count", "last_used_at", "backed_up"])
        from .api import start_session

        start_session(request, user)
    return {"authenticated": True}


def register_passkey_routes(api, db_endpoint):
    @api.get("/api/account/passkeys")
    @db_endpoint
    def list_keys(request: Request):
        user = user_for(request)
        return {
            "enabled": settings.WEBAUTHN_ENABLED,
            "items": [
                passkey_json(key)
                for key in Passkey.objects.filter(user=user, revoked_at__isnull=True).order_by("created_at")
            ],
        }

    @api.post("/api/account/passkeys/register/options")
    @db_endpoint
    def enroll_options(request: Request):
        return enrollment_options(request, EnrollmentInput.model_validate_json(request.body))

    @api.post("/api/account/passkeys/register/verify")
    @db_endpoint
    def enroll_verify(request: Request):
        return enrollment_verify(request, VerifyInput.model_validate_json(request.body))

    @api.post("/api/auth/passkeys/options")
    @db_endpoint
    def login_options(request: Request):
        return authentication_options(request, LoginOptionsInput.model_validate_json(request.body))

    @api.post("/api/auth/passkeys/verify")
    @db_endpoint
    def login_verify(request: Request):
        return authentication_verify(request, VerifyInput.model_validate_json(request.body))

    @api.post("/api/account/passkeys/{passkey_id}/revoke")
    @db_endpoint
    def revoke_key(request: Request, passkey_id: UUID):
        data = ProofInput.model_validate_json(request.body)
        user = prove_account(request, data.current_password)
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=user.pk)
            if not Passkey.objects.filter(pk=passkey_id, user=user).update(revoked_at=timezone.now()):
                fail("not_found", "Passkey not found", 404)
        return {"ok": True}
