"""Real HMAC, revocable bearer launch, recovery and purpose-bound confirmation."""

from datetime import timedelta
from urllib.parse import parse_qsl, quote, urlencode

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone
from telegram_fixtures import BOT_TOKEN, sign_init_data
from test_accounts import make_invite, request_for

from household.accounts import account_snapshot, create_household, revoke_device_sessions, user_for
from household.api import actor_for
from household.kernel import KernelError
from household.lifecycle import AccountProof, account_proof
from household.models import (
    DeviceSession,
    Member,
    TelegramAccount,
    TelegramLinkToken,
    TelegramMessage,
    UserPreference,
)
from household.telegram_api import (
    ConfirmInput,
    JoinInput,
    RecoverVerifyInput,
    RecoveryInput,
    RegisterInput,
    SessionInput,
    complete_link,
    confirmation,
    consume_confirmation,
    create_linked_user,
    exchange,
    recovery_request,
    recovery_verify,
)
from household.telegram_auth import (
    ChannelSession,
    decrypt,
    digest,
    issue_session,
    launch_fingerprint,
    validate_init_data,
)
from household.telegram_messages import bot_locale


@pytest.fixture(autouse=True)
def telegram_settings(settings):
    settings.TELEGRAM_MODE = "polling"
    settings.TELEGRAM_BOT_TOKEN = BOT_TOKEN
    settings.TELEGRAM_BOT_USERNAME = "household_fixture_bot"
    settings.SITE_URL = "https://household.example"


def linked(owner, telegram_id=987654321):
    return TelegramAccount.objects.create(
        user=owner.user, telegram_id=telegram_id, dm_chat_id=telegram_id, language_code="ru"
    )


def bearer_request(token, user):
    request = request_for(user)
    request.META["HTTP_AUTHORIZATION"] = "Bearer " + token
    return request


@pytest.mark.parametrize("case", ["tampered", "expired", "future", "duplicate", "bot", "bad_id"])
def test_launch_hmac_age_and_structure_reject_invalid_data(case):
    raw = sign_init_data()
    if case == "tampered":
        raw = raw.replace("Test+person", "Other+person")
    elif case == "expired":
        raw = sign_init_data(auth_date=int(timezone.now().timestamp()) - 601)
    elif case == "future":
        raw = sign_init_data(auth_date=int(timezone.now().timestamp()) + 31)
    elif case == "duplicate":
        raw += "&auth_date=123"
    elif case == "bot":
        raw = sign_init_data(user={"id": 123, "is_bot": True})
    else:
        raw = sign_init_data(user={"id": True})
    with pytest.raises(KernelError) as error:
        validate_init_data(raw)
    assert error.value.code == "telegram_init_data"


def test_valid_launch_produces_one_use_encrypted_ticket_and_links_password_account(owner):
    raw = sign_init_data(start_param="inv_abc")
    result = exchange(request_for(owner.user), SessionInput(init_data=raw))
    assert result["linked"] is False and result["start_param"] == "inv_abc"
    ticket = TelegramLinkToken.objects.get(purpose="ticket")
    assert ticket.key_hash != result["ticket"] and "Test person" not in ticket.payload_encrypted
    session = complete_link(owner.user, result["ticket"])
    assert session["token"].startswith("hh_tg_")
    assert DeviceSession.objects.get(channel="telegram").launch_hash == launch_fingerprint(raw)
    with pytest.raises(KernelError):
        complete_link(owner.user, result["ticket"])


def test_invited_telegram_account_is_passwordless_and_bad_invite_rolls_back(owner):
    make_invite(owner)
    ticket = exchange(request_for(owner.user), SessionInput(init_data=sign_init_data()))["ticket"]
    with pytest.raises(KernelError):
        create_linked_user(JoinInput(ticket=ticket, name="New family", invite_token="x" * 43), invited=True)
    assert not get_user_model().objects.filter(username="tg_987654321").exists()
    result = create_linked_user(
        JoinInput(ticket=ticket, name="New family", invite_token="hh_inv_" + "x" * 43), invited=True
    )
    user = get_user_model().objects.get(username="tg_987654321")
    assert not user.has_usable_password()
    assert Member.objects.get(user=user).household_id == owner.household_id
    assert user_for(bearer_request(result["token"], owner.user)).pk == user.pk


def test_telegram_household_creator_requires_validated_password(owner):
    ticket = exchange(request_for(owner.user), SessionInput(init_data=sign_init_data()))["ticket"]
    result = create_linked_user(
        RegisterInput(
            ticket=ticket,
            name="New owner",
            household_name="New home",
            password="Household-new-owner-passphrase!98",
        ),
        invited=False,
    )
    actor = actor_for(bearer_request(result["token"], owner.user))
    assert actor.role == "owner" and actor.user.has_usable_password()


def test_bearer_ignores_cookie_user_and_selection_and_persists_own_household(owner, another_home):
    account = linked(owner)
    second = create_household(owner.user, "Second home")
    token = issue_session(account)["token"]
    request = bearer_request(token, another_home.user)
    request.session["active_household_id"] = str(another_home.household_id)
    request.session.save()
    cookie_key = request.session.session_key
    assert user_for(request).pk == owner.user_id
    assert isinstance(request.session, ChannelSession)
    request.session["active_household_id"] = str(second.household_id)
    request.session.save()
    assert actor_for(bearer_request(token, another_home.user)).pk == second.pk
    assert SessionStore(cookie_key)["active_household_id"] == str(another_home.household_id)
    account.refresh_from_db()
    assert account.active_household_id == second.household_id


@pytest.mark.parametrize("variant", ["same", "reordered", "encoding"])
def test_revoked_launch_cannot_reissue_bearer_with_equivalent_init_data(owner, variant):
    linked(owner)
    raw = sign_init_data()
    session = exchange(request_for(owner.user), SessionInput(init_data=raw))
    revoke_device_sessions(owner.user, DeviceSession.objects.filter(user=owner.user))
    with pytest.raises(KernelError):
        user_for(bearer_request(session["token"], owner.user))
    if variant == "reordered":
        raw = urlencode(list(reversed(parse_qsl(raw))))
    elif variant == "encoding":
        raw = urlencode(parse_qsl(raw), quote_via=quote)
    with pytest.raises(KernelError) as error:
        exchange(request_for(owner.user), SessionInput(init_data=raw))
    assert error.value.code == "telegram_launch_revoked"
    fresh = sign_init_data(query_id="fresh-launch")
    assert exchange(request_for(owner.user), SessionInput(init_data=fresh))["linked"]


def test_password_change_or_expiry_invalidates_bearer_even_before_cleanup(owner):
    account = linked(owner)
    token = issue_session(account)["token"]
    owner.user.set_password("Changed-test-passphrase-123!")
    owner.user.save()
    with pytest.raises(KernelError):
        user_for(bearer_request(token, owner.user))
    fresh = issue_session(account)["token"]
    DeviceSession.objects.filter(user=owner.user).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(KernelError):
        user_for(bearer_request(fresh, owner.user))


def test_recovery_code_is_encrypted_attempt_limited_single_use_and_revokes_devices(owner):
    account = linked(owner)
    old = issue_session(account)["token"]
    request = request_for(owner.user)
    assert recovery_request(request, RecoveryInput(username=owner.user.username)) == {"ok": True}
    pending = TelegramMessage.objects.get(purpose="recovery")
    import re

    code = re.search(r"\b[0-9]{8}\b", decrypt(pending.payload_encrypted)["text"]).group()
    assert code not in pending.payload_encrypted
    row = TelegramLinkToken.objects.get(purpose="recover")
    assert code != row.key_hash
    assert recovery_request(request, RecoveryInput(username="no-such-user")) == {"ok": True}
    assert TelegramMessage.objects.filter(purpose="recovery").count() == 1
    data = RecoverVerifyInput(
        username=owner.user.username, code=code, new_password="Recovered-new-passphrase-239!"
    )
    assert recovery_verify(request, data) == {"ok": True}
    with pytest.raises(KernelError):
        recovery_verify(request, data)
    with pytest.raises(KernelError):
        user_for(bearer_request(old, owner.user))
    owner.user.refresh_from_db()
    assert owner.user.check_password(data.new_password)


def test_recovery_three_wrong_guesses_remain_spent(owner):
    linked(owner)
    request = request_for(owner.user)
    recovery_request(request, RecoveryInput(username=owner.user.username))
    wrong = RecoverVerifyInput(
        username=owner.user.username, code="00000000", new_password="New-long-passphrase-78!"
    )
    for _ in range(4):
        with pytest.raises(KernelError):
            recovery_verify(request, wrong)
    assert TelegramLinkToken.objects.get(purpose="recover").attempts == 3


def test_passwordless_confirmation_requires_bot_click_same_device_purpose_and_one_use(owner):
    account = linked(owner)
    owner.user.set_unusable_password()
    owner.user.save()
    token = issue_session(account)["token"]
    request = bearer_request(token, owner.user)
    user_for(request)
    result = confirmation(request, ConfirmInput(purpose="password_set"))
    row = TelegramLinkToken.objects.get(purpose="confirm")
    with pytest.raises(KernelError):
        consume_confirmation(request, owner.user, "password_set", result["token"])
    row.confirmed_at = timezone.now()
    row.save()
    other = bearer_request(issue_session(account)["token"], owner.user)
    user_for(other)
    with pytest.raises(KernelError):
        consume_confirmation(other, owner.user, "password_set", result["token"])
    with pytest.raises(KernelError):
        consume_confirmation(request, owner.user, "account_delete", result["token"])
    assert (
        account_proof(request, AccountProof(confirmation_token=result["token"]), "password_set")[0]
        == owner.user_id
    )
    with pytest.raises(KernelError):
        consume_confirmation(request, owner.user, "password_set", result["token"])


def test_bot_language_uses_personal_preference_before_telegram_then_household(owner):
    account = linked(owner)
    assert bot_locale(account, owner) == "ru"
    UserPreference.objects.create(user=owner.user, locale="en")
    assert bot_locale(account, owner) == "en"
    assert account_snapshot(request_for(owner.user))["telegram"]["linked"]


def test_password_change_can_revoke_other_same_launch_sessions_and_preserve_current(owner):
    account = linked(owner)
    launch = launch_fingerprint(sign_init_data())
    current = issue_session(account, launch_hash=launch)
    other = issue_session(account, launch_hash=launch)
    current_device = DeviceSession.objects.get(key_hash=digest(current["token"]))
    other_device = DeviceSession.objects.get(key_hash=digest(other["token"]))
    revoke_device_sessions(
        owner.user,
        DeviceSession.objects.filter(pk=other_device.pk),
        preserve_key_hash=current_device.key_hash,
    )
    current_device.refresh_from_db()
    other_device.refresh_from_db()
    assert current_device.revoked_at is None and other_device.revoked_at is not None
