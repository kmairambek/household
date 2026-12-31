"""Real WebAuthn CBOR and P-256 signatures; no mocked signature verifier."""

import base64
import hashlib
import json
import secrets
import struct
from datetime import timedelta
from uuid import UUID

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone
from test_accounts import request_for

from household.kernel import KernelError
from household.models import Passkey, PasskeyChallenge, UserPreference
from household.passkeys import (
    EnrollmentInput,
    LoginOptionsInput,
    VerifyInput,
    authentication_options,
    authentication_verify,
    enrollment_options,
    enrollment_verify,
)


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class Authenticator:
    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.id = secrets.token_bytes(32)

    def client_data(self, kind, challenge, origin):
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False}
        ).encode()

    def register(self, challenge, origin="http://localhost:8088", rp="localhost", flags=0x45):
        key = self.private.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: key.x.to_bytes(32), -3: key.y.to_bytes(32)}
        auth = hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", 0)
        auth += bytes(16) + struct.pack(">H", len(self.id)) + self.id + cbor2.dumps(cose)
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(self.client_data("webauthn.create", challenge, origin)),
                "attestationObject": b64(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})),
                "transports": ["internal"],
            },
        }

    def authenticate(
        self, challenge, handle, origin="http://localhost:8088", rp="localhost", flags=0x05, counter=1
    ):
        client = self.client_data("webauthn.get", challenge, origin)
        auth = hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", counter)
        signature = self.private.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(client),
                "authenticatorData": b64(auth),
                "signature": b64(signature),
                "userHandle": b64(handle),
            },
        }


def enroll(owner):
    request = request_for(owner.user)
    options = enrollment_options(
        request, EnrollmentInput(label="Test passkey", current_password="Household-test-password-42")
    )
    authenticator = Authenticator()
    credential = authenticator.register(options["options"]["challenge"])
    result = enrollment_verify(
        request, VerifyInput(challenge_id=UUID(options["challenge_id"]), credential=credential)
    )
    assert result == {"ok": True}
    return authenticator, request


def login_payload(owner, authenticator, **kwargs):
    request = request_for(AnonymousUser())
    options = authentication_options(request, LoginOptionsInput(username=owner.user.username))
    handle = UserPreference.objects.get(user=owner.user).passkey_user_handle.bytes
    credential = authenticator.authenticate(options["options"]["challenge"], handle, **kwargs)
    return request, VerifyInput(challenge_id=UUID(options["challenge_id"]), credential=credential)


def test_passkey_enrollment_and_login_verify_real_signature(owner):
    authenticator, _ = enroll(owner)
    key = Passkey.objects.get(user=owner.user)
    assert bytes(key.credential_id) == authenticator.id and key.sign_count == 0
    request, data = login_payload(owner, authenticator)
    assert authentication_verify(request, data) == {"authenticated": True}
    assert request.user.pk == owner.user_id
    key.refresh_from_db()
    assert key.sign_count == 1 and key.last_used_at is not None
    with pytest.raises(KernelError) as exc:
        authentication_verify(request, data)
    assert exc.value.code == "passkey_challenge"


@pytest.mark.parametrize(
    "kwargs", [{"origin": "https://evil.example"}, {"rp": "evil.example"}, {"flags": 0x41}]
)
def test_enrollment_rejects_wrong_origin_rp_or_missing_user_verification(owner, kwargs):
    request = request_for(owner.user)
    options = enrollment_options(
        request, EnrollmentInput(label="Test", current_password="Household-test-password-42")
    )
    data = VerifyInput(
        challenge_id=UUID(options["challenge_id"]),
        credential=Authenticator().register(options["options"]["challenge"], **kwargs),
    )
    with pytest.raises(KernelError) as exc:
        enrollment_verify(request, data)
    assert exc.value.code == "invalid_passkey"
    assert not Passkey.objects.exists()
    assert PasskeyChallenge.objects.get(pk=data.challenge_id).used_at is not None


def test_enrollment_requires_current_password_and_session_binding(owner):
    request = request_for(owner.user)
    with pytest.raises(KernelError) as exc:
        enrollment_options(request, EnrollmentInput(label="Test", current_password="wrong-password"))
    assert exc.value.code == "invalid_password"
    options = enrollment_options(
        request, EnrollmentInput(label="Test", current_password="Household-test-password-42")
    )
    other_device = request_for(owner.user)
    other_device.session.save()
    data = VerifyInput(
        challenge_id=UUID(options["challenge_id"]),
        credential=Authenticator().register(options["options"]["challenge"]),
    )
    with pytest.raises(KernelError) as exc:
        enrollment_verify(other_device, data)
    assert exc.value.code == "passkey_challenge"
    assert not Passkey.objects.exists()


def test_expired_ceremony_and_password_change_invalidate_enrollment(owner):
    request = request_for(owner.user)
    options = enrollment_options(
        request, EnrollmentInput(label="Test", current_password="Household-test-password-42")
    )
    data = VerifyInput(
        challenge_id=UUID(options["challenge_id"]),
        credential=Authenticator().register(options["options"]["challenge"]),
    )
    PasskeyChallenge.objects.filter(pk=data.challenge_id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(KernelError) as exc:
        enrollment_verify(request, data)
    assert exc.value.code == "passkey_challenge"
    options = enrollment_options(
        request, EnrollmentInput(label="Test", current_password="Household-test-password-42")
    )
    data = VerifyInput(
        challenge_id=UUID(options["challenge_id"]),
        credential=Authenticator().register(options["options"]["challenge"]),
    )
    owner.user.set_password("Different-password-43")
    owner.user.save()
    with pytest.raises(KernelError) as exc:
        enrollment_verify(request, data)
    assert exc.value.code == "access_changed"


@pytest.mark.parametrize(
    "kwargs", [{"origin": "https://evil.example"}, {"rp": "evil.example"}, {"flags": 0x01}]
)
def test_authentication_rejects_origin_rp_and_missing_verification(owner, kwargs):
    authenticator, _ = enroll(owner)
    request, data = login_payload(owner, authenticator, **kwargs)
    with pytest.raises(KernelError) as exc:
        authentication_verify(request, data)
    assert exc.value.code == "invalid_credentials"
    assert Passkey.objects.get(user=owner.user).sign_count == 0


def test_authentication_rejects_bad_signature_and_wrong_account_handle(owner):
    authenticator, _ = enroll(owner)
    request, data = login_payload(owner, authenticator)
    data.credential["response"]["signature"] = b64(b"invalid signature")
    with pytest.raises(KernelError):
        authentication_verify(request, data)
    request, data = login_payload(owner, authenticator)
    data.credential["response"]["userHandle"] = b64(secrets.token_bytes(16))
    with pytest.raises(KernelError):
        authentication_verify(request, data)


def test_authentication_rejects_revoked_key_and_regressing_counter(owner):
    authenticator, _ = enroll(owner)
    request, data = login_payload(owner, authenticator)
    Passkey.objects.filter(user=owner.user).update(sign_count=5)
    with pytest.raises(KernelError):
        authentication_verify(request, data)
    request, data = login_payload(owner, authenticator, counter=6)
    Passkey.objects.filter(user=owner.user).update(revoked_at=timezone.now())
    with pytest.raises(KernelError):
        authentication_verify(request, data)


def test_unknown_username_never_accepts_another_users_credential(owner):
    authenticator, _ = enroll(owner)
    request = request_for(AnonymousUser())
    options = authentication_options(request, LoginOptionsInput(username="nonexistent"))
    handle = UserPreference.objects.get(user=owner.user).passkey_user_handle.bytes
    data = VerifyInput(
        challenge_id=UUID(options["challenge_id"]),
        credential=authenticator.authenticate(options["options"]["challenge"], handle),
    )
    with pytest.raises(KernelError) as exc:
        authentication_verify(request, data)
    assert exc.value.code == "invalid_credentials"
