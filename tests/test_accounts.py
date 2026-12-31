"""Membership changes and credentials preserve the household authority boundary."""

import json
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory
from django.utils import timezone

from household.accounts import accept_invite, create_household, key_hash
from household.api import actor_for, register
from household.kernel import KernelError, execute
from household.models import HouseholdInvite, Member
from tests.sample_space import sample_space


def test_remembering_existing_device_does_not_overwrite_later_household_switch(owner):
    from django.contrib.sessions.backends.db import SessionStore

    from household.accounts import remember_session

    request = request_for(owner.user)
    request.session["active_household_id"] = str(owner.household_id)
    request.session.save()
    request.session.modified = False
    newer = SessionStore(session_key=request.session.session_key)
    newer["active_household_id"] = "newer-selection"
    newer.save()
    remember_session(request, owner.user)
    assert SessionStore(session_key=request.session.session_key)["active_household_id"] == "newer-selection"


def make_invite(owner, token="hh_inv_" + "x" * 43, **kwargs):
    return HouseholdInvite.objects.create(
        household=owner.household,
        created_by=owner,
        key_hash=key_hash(token),
        role="member",
        expires_at=timezone.now() + timedelta(days=7),
        **kwargs,
    )


def request_for(user, data=None):
    request = RequestFactory().post(
        "/api/auth/register", json.dumps(data or {}), content_type="application/json"
    )
    SessionMiddleware(lambda r: None).process_request(request)
    request.user = user
    return request


def test_one_account_can_own_multiple_isolated_households(owner):
    second = create_household(owner.user, "Second home")
    assert second.user_id == owner.user_id
    assert second.household_id != owner.household_id
    request = request_for(owner.user)
    request.session["active_household_id"] = str(second.household_id)
    request.session.modified = False
    assert actor_for(request).pk == second.pk
    assert request.session.modified is False
    request.META["HTTP_X_HOUSEHOLD_ID"] = str(owner.household_id)
    with pytest.raises(KernelError) as exc:
        actor_for(request)
    assert exc.value.code == "household_changed"


def test_invitation_is_hash_only_and_one_use(owner, another_home):
    token = "hh_inv_" + "x" * 43
    invite = make_invite(owner, token)
    membership = accept_invite(another_home.user, token)
    assert membership.household_id == owner.household_id
    assert membership.role == "member"
    invite.refresh_from_db()
    assert invite.key_hash != token
    assert invite.accepted_by_id == another_home.user_id
    with pytest.raises(KernelError) as exc:
        accept_invite(another_home.user, token)
    assert exc.value.code == "invalid_invite"
    assert Member.objects.filter(user=another_home.user).count() == 2


@pytest.mark.parametrize("reason", ["expired", "revoked", "issuer_removed", "issuer_demoted"])
def test_invalid_invitation_cannot_grant_membership(owner, another_home, reason):
    token = "hh_inv_" + "x" * 43
    invite = make_invite(owner, token)
    if reason == "expired":
        invite.expires_at = timezone.now() - timedelta(seconds=1)
    elif reason == "revoked":
        invite.revoked_at = timezone.now()
    elif reason == "issuer_removed":
        owner.is_active = False
        owner.save()
    elif reason == "issuer_demoted":
        owner.role = "adult"
        owner.save()
    invite.save()
    with pytest.raises(KernelError) as exc:
        accept_invite(another_home.user, token)
    assert exc.value.code == "invalid_invite"
    assert not Member.objects.filter(user=another_home.user, household=owner.household).exists()


def test_inactive_actor_cannot_execute_using_stale_object(owner):
    Member.objects.filter(pk=owner.pk).update(is_active=False)
    with pytest.raises(KernelError) as exc:
        execute(owner, sample_space(0, "removed-actor"))
    assert exc.value.code == "unauthorized"


def test_invited_registration_when_open_registration_disabled(owner, settings):
    settings.HOUSEHOLD_REGISTRATION = False
    token = "hh_inv_" + "x" * 43
    make_invite(owner, token)
    data = {
        "username": "invited",
        "name": "Invited",
        "password": "Long-test-only-passphrase-987!",
        "invite_token": token,
    }
    request = request_for(AnonymousUser(), data)
    assert register.__wrapped__(request) == {"authenticated": True}
    user = get_user_model().objects.get(username="invited")
    assert Member.objects.get(user=user).household_id == owner.household_id
    assert request.session.get("active_household_id") == str(owner.household_id)


def test_failed_invited_registration_rolls_back_account(owner, settings):
    settings.HOUSEHOLD_REGISTRATION = False
    request = request_for(
        AnonymousUser(),
        {
            "username": "invalidinvite",
            "name": "Invited",
            "password": "Long-test-only-passphrase-987!",
            "invite_token": "hh_inv_" + "z" * 43,
        },
    )
    with pytest.raises(KernelError) as exc:
        register.__wrapped__(request)
    assert exc.value.code == "invalid_invite"
    assert not get_user_model().objects.filter(username="invalidinvite").exists()
