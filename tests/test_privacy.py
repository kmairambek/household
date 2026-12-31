"""What leaves the server, for whom, and that it is shown first. The provider here is a fake that keeps
everything it receives."""

import json
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.contrib.auth import get_user_model

from household import cloud, own_account
from household.agent import provider_info, run_turn
from household.agent_api import PrivacyInput, set_privacy
from household.kernel import KernelError, execute
from household.models import ChangeSet, CloudRequest, Member, ProviderAccount
from household_sdk.contracts import ChangeRequest

MARKS = ("Zerelda", "Quimby", "zq-login", "sealed-canary", "private-canary")
CLOUD, ACCOUNT = "models.example", "api.openai.com"


@pytest.fixture
def home(owner, settings):
    settings.AI_ALLOW_CLOUD = True
    settings.AI_CLOUD_BASE_URL, settings.AI_CLOUD_MODELS = f"https://{CLOUD}/v1", ["big-model"]
    settings.AI_LOCAL_BASE_URL, settings.AI_LOCAL_MODELS = "http://localhost:11434/v1", ["small-model"]
    settings.AI_PROVIDER, settings.AI_MODEL, settings.AI_API_KEY = "local", "small-model", "provider-key"
    place = owner.household
    place.name, place.ai_provider, place.ai_model = "Quimby Manor", "cloud", "big-model"
    place.cloud_enabled = place.cloud_records_enabled = True
    place.save()
    user = owner.user
    user.username, user.first_name = "zq-login", "Zerelda"
    user.save()
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "secret", "label": "Secret", "kind": "text", "sealed": True},
    ]
    other = Member.objects.create(
        user=get_user_model().objects.create_user("second"), household=place, role="adult"
    )
    apply(
        owner,
        {
            "op": "schema.put_type",
            "key": "walk",
            "definition": {"label": "Walk", "plural": "Walks", "title_field": "title", "fields": fields},
        },
        {
            "op": "records.create",
            "key": "lake",
            "type_key": "walk",
            "data": {"title": "Around the lake", "secret": "sealed-canary"},
        },
    )
    apply(
        other,
        {
            "op": "records.create",
            "key": "hidden",
            "type_key": "walk",
            "visibility": "private",
            "data": {"title": "private-canary"},
        },
    )
    return owner


def apply(actor, *operations):
    actor.household.refresh_from_db()
    execute(
        actor,
        ChangeRequest(
            expected_version=actor.household.version,
            idempotency_key=f"setup-{actor.pk}-{actor.household.version}",
            summary="Setup",
            operations=list(operations),
        ),
    )


def second(home):
    return Member.objects.select_related("user", "household").get(household=home.household, role="adult")


@contextmanager
def provider(replies, seen, status=200):
    """Answers in order. An exception in the list is a broken connection."""
    remaining = list(replies)

    def handler(request):
        seen.append((request.url.host, request.read().decode()))
        if request.url.path == "/api/show":
            return httpx.Response(200, json={})
        reply = remaining.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = json.dumps(reply)
        if request.url.path.endswith("/responses"):
            events = [
                {"type": "response.output_text.delta", "delta": text[:5]},
                {"type": "response.output_text.delta", "delta": text[5:]},
                {"type": "response.completed"},
            ]
            return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": text}})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    real = httpx.Client
    with patch("httpx.Client", side_effect=lambda **_: real(transport=httpx.MockTransport(handler))):
        yield


READ = {"summary": "Look", "queries": [{"type_key": "walk"}]}
WRONG = {"summary": "Rename", "operations": [{"op": "records.update", "key": "nowhere", "data": {}}]}
RIGHT = {
    "summary": "Rename a walk",
    "reply": "Renamed.",
    "operations": [{"op": "records.update", "key": "lake", "data": {"title": "Around the pond"}}],
}
ASK = "Rename the walk Around the lake to Around the pond"
DARK = "Use dark mode"
THEME = {"summary": "Dark theme", "operations": [{"op": "ui.set_theme", "scheme": "dark"}]}


def test_every_request_is_shown_first_and_no_name_or_private_value_leaves(home):
    seen, shown = [], []
    with provider([READ, WRONG, httpx.ConnectError("down"), RIGHT], seen):
        result = run_turn(home, ASK, "turn-privacy-1")
        while "approval" in result:
            waiting = result["approval"]
            # Nothing has left yet, and this is the very text that will.
            assert all(body != waiting["raw"] for _, body in seen)
            assert waiting["policy"] == {"host": CLOUD, "known": False, "name": CLOUD}
            shown.append(waiting["raw"])
            try:
                result = run_turn(home, ASK, "turn-privacy-1", approve_request=waiting["id"])
            except KernelError as error:
                assert error.code == "provider_error"
                # Asking again repeats a request that was already agreed to. It does not go anywhere new.
                result = run_turn(home, ASK, "turn-privacy-1")
    assert result["change"] and [host for host, _ in seen] == [CLOUD] * 4
    assert [body for _, body in seen] == [shown[0], shown[1], shown[2], shown[2]]
    assert "Around the lake" in seen[-1][1]
    for _, body in seen:
        assert not [mark for mark in MARKS if mark.casefold() in body.casefold()]
        assert str(home.household_id) not in body and "provider-key" not in body
    kept = cloud.receipts(home)
    assert [(item["status"], item["sends"]) for item in reversed(kept)] == [
        ("answered", 1),
        ("answered", 1),
        ("answered", 2),
    ]
    assert cloud.receipt(home, kept[0]["id"])["raw"] == shown[2]


def test_nothing_is_sent_before_the_sender_agrees(home):
    seen = []
    with provider([RIGHT], seen):
        waiting = run_turn(home, ASK, "turn-privacy-2")["approval"]
        assert run_turn(home, ASK, "turn-privacy-2")["approval"]["id"] == waiting["id"]
        assert not seen and not cloud.receipts(home)
        with pytest.raises(KernelError) as refused:
            run_turn(second(home), ASK, "turn-privacy-other", approve_request=waiting["id"])
        assert refused.value.code == "approval_expired" and not seen
        with pytest.raises(KernelError):
            cloud.receipt(second(home), waiting["id"])
        # What the request would say has changed meanwhile, so it is shown again instead of sent.
        apply(second(home), {"op": "ui.set_theme", "scheme": "dark"})
        again = run_turn(home, ASK, "turn-privacy-2", approve_request=waiting["id"])
        assert again["approval"]["id"] != waiting["id"] and not seen


def test_a_person_can_agree_to_the_rest_of_one_message(home):
    seen = []
    with provider([READ, RIGHT], seen):
        waiting = run_turn(home, ASK, "turn-privacy-3")["approval"]
        done = run_turn(home, ASK, "turn-privacy-3", approve_request=waiting["id"], approve_rest=True)
        assert done["change"] and len(seen) == 2 and len(cloud.receipts(home)) == 2
        assert "approval" in run_turn(home, "Rename the walk again to Pond", "turn-privacy-4")


def test_local_never_falls_back_to_cloud(home):
    set_privacy(home, PrivacyInput(mode="local"))
    home.refresh_from_db()
    assert provider_info(home)["provider"] == "local" and not provider_info(home)["cloud"]
    seen = []
    with provider([httpx.ConnectError("down")], seen), pytest.raises(KernelError):
        run_turn(home, ASK, "turn-local-1")
    assert {host for host, _ in seen} == {"localhost"}
    assert not CloudRequest.objects.exists()


def test_a_choice_that_is_no_longer_allowed_stops_the_assistant(home, settings):
    set_privacy(home, PrivacyInput(mode="cloud"))
    home.household.cloud_enabled = False
    home.household.save()
    home.refresh_from_db()
    info = provider_info(home)
    assert not info["enabled"] and info["modes"] == ["local"]
    seen = []
    with provider([], seen), pytest.raises(KernelError) as refused:
        run_turn(home, ASK, "turn-stopped-1")
    assert refused.value.code == "provider_disabled" and not seen
    with pytest.raises(KernelError) as refused:
        set_privacy(home, PrivacyInput(mode="cloud"))
    assert refused.value.code == "mode_not_allowed"
    set_privacy(home, PrivacyInput(mode="off"))
    home.refresh_from_db()
    assert provider_info(home)["provider"] == "disabled"
    # The owner turning the assistant off leaves nothing to choose.
    home.household.ai_provider = "disabled"
    home.household.save()
    assert provider_info(second(home))["modes"] == []


def test_telegram_cannot_send_what_nobody_was_shown(home):
    from household.models import TelegramAccount

    account = TelegramAccount.objects.create(user=home.user, telegram_id=77, dm_chat_id=77)
    seen = []
    with provider([THEME], seen):
        with pytest.raises(KernelError) as refused:
            run_turn(home, DARK, "tg:privacy", source="telegram", telegram_account_id=account.pk)
        assert refused.value.code == "preview_required" and not seen
        set_privacy(home, PrivacyInput(mode="cloud", preview=False))
        home.refresh_from_db()
        assert run_turn(home, DARK, "tg:privacy-2", source="telegram", telegram_account_id=account.pk)[
            "change"
        ]
    assert len(cloud.receipts(home)) == 1


def test_receipts_can_be_forgotten(home):
    with provider([THEME], []):
        waiting = run_turn(home, DARK, "turn-forget-1")["approval"]
        run_turn(home, DARK, "turn-forget-1", approve_request=waiting["id"])
    row = CloudRequest.objects.get(pk=waiting["id"])
    assert DARK not in row.body_encrypted + row.answer_encrypted
    cloud.forget_receipts(home)
    assert not CloudRequest.objects.exists() and ChangeSet.objects.filter(source="agent").exists()


@contextmanager
def account_provider(seen, scope=own_account.SCOPES, token_status=200):
    """A stand-in for the documented sign-in, model list and streamed replies."""
    issued = {"count": 0}

    def handler(request):
        body = request.read().decode()
        seen.append((request.method, request.url.path, body, request.headers.get("authorization", "")))
        if request.url.path == "/api/accounts/oauth/token":
            issued["count"] += 1
            number = issued["count"]
            return httpx.Response(
                token_status,
                json={
                    "access_token": f"access-{number}",
                    "refresh_token": f"refresh-{number}",
                    "expires_in": 3600,
                    "scope": scope,
                },
            )
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": "plan-model", "display_name": "Plan model", "visibility": "list"},
                        {"slug": "internal", "visibility": "hide"},
                    ]
                },
            )
        if request.url.path == "/v1/responses":
            events = [
                {"type": "response.output_text.delta", "delta": json.dumps(THEME)},
                {"type": "response.completed"},
            ]
            return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))
        return httpx.Response(404, json={})

    real = httpx.Client
    with patch("httpx.Client", side_effect=lambda **_: real(transport=httpx.MockTransport(handler))):
        yield


def connect(actor):
    started = own_account.start(actor, 8088)
    asked = {key: values[0] for key, values in parse_qs(urlparse(started["url"]).query).items()}
    assert asked["client_id"] == "dynamic_agent_client" and asked["code_challenge_method"] == "S256"
    assert asked["redirect_uri"] == "http://127.0.0.1:8088/api/agent/account/callback"
    return asked["redirect_uri"] + f"?code=one-time&client_id=issued-client&state={asked['state']}"


def test_a_persons_own_account_answers_only_that_person(home):
    seen = []
    with account_provider(seen):
        address = connect(home)
        with pytest.raises(KernelError):
            own_account.finish_address(second(home), address)
        assert own_account.finish_address(home, address) == {
            "connected": True,
            "model": "plan-model",
            "models": [{"id": "plan-model", "label": "Plan model"}],
        }
        with pytest.raises(KernelError) as used:
            own_account.finish_address(home, address)
        assert used.value.code == "account_expired"
        set_privacy(home, PrivacyInput(mode="account"))
        home.refresh_from_db()
        with pytest.raises(KernelError):
            set_privacy(second(home), PrivacyInput(mode="account"))
        waiting = run_turn(home, DARK, "turn-account-1")["approval"]
        assert waiting["policy"]["host"] == ACCOUNT and waiting["model"] == "plan-model"
        assert run_turn(home, DARK, "turn-account-1", approve_request=waiting["id"])["change"]
    _, path, body, bearer = seen[-1]
    sent = json.loads(body)
    assert path == "/v1/responses" and bearer == "Bearer access-1" and body == waiting["raw"]
    assert sent["store"] is False and sent["stream"] is True
    assert set(sent) == {"model", "instructions", "input", "store", "stream"}
    assert all(item["role"] != "system" for item in sent["input"])
    assert not [mark for mark in MARKS if mark in body]
    stored = ProviderAccount.objects.get(member=home)
    assert "access-1" not in stored.tokens_encrypted and stored.client_id == "issued-client"


def test_an_own_account_renews_its_access_and_can_be_disconnected(home):
    from datetime import timedelta

    from django.utils import timezone

    seen = []
    with account_provider(seen):
        own_account.finish_address(home, connect(home))
        ProviderAccount.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        assert own_account.access_token(home) == "access-2"
        renewal = parse_qs(seen[-1][2])
        assert renewal["refresh_token"] == ["refresh-1"] and renewal["client_id"] == ["issued-client"]
        assert own_account.access_token(home) == "access-2"
        set_privacy(home, PrivacyInput(mode="account"))
        own_account.disconnect(home)
    home.refresh_from_db()
    assert home.ai_mode == "off" and not ProviderAccount.objects.exists()
    assert not provider_info(home)["enabled"]


def test_an_account_without_plan_use_is_not_connected(home):
    with account_provider([], scope="openid profile email"):
        with pytest.raises(KernelError) as refused:
            own_account.finish_address(home, connect(home))
    assert refused.value.code == "account_declined"
    assert not own_account.snapshot(home)["connected"]


def test_leaving_takes_the_sign_in_and_the_receipts_along(home):
    from household.cloud import forget_member
    from household.lifecycle import delete_account, export_documents

    with provider([THEME], []):
        waiting = run_turn(home, DARK, "turn-leave-1")["approval"]
        run_turn(home, DARK, "turn-leave-1", approve_request=waiting["id"])
    with account_provider([]):
        own_account.finish_address(home, connect(home))
    other = second(home)
    with account_provider([]):
        own_account.finish_address(other, connect(other))
    exported = json.loads("".join(export_documents(home)))
    assert exported["sent_to_providers"][0]["raw"] == waiting["raw"]
    assert not json.loads("".join(export_documents(other)))["sent_to_providers"]
    delete_account((other.user_id, other.user.password))
    assert ProviderAccount.objects.get().member_id == home.pk
    assert CloudRequest.objects.count() == 1
    forget_member(home.household_id)
    assert not ProviderAccount.objects.exists() and not CloudRequest.objects.exists()


def test_an_outside_model_gets_only_the_names_a_message_used(home):
    other = second(home)
    other.user.first_name = "Robin"
    other.user.save()
    fields = [
        {"key": "title", "label": "Title", "kind": "text", "required": True},
        {"key": "who", "label": "Who", "kind": "member"},
    ]
    walk = {"label": "Trip", "plural": "Trips", "title_field": "title", "fields": fields}
    apply(home, {"op": "schema.put_type", "key": "trip", "definition": walk})
    set_privacy(home, PrivacyInput(mode="cloud", preview=False))
    home.refresh_from_db()
    robin, seen = f"member_{other.pk}", []

    def saying(who):
        operation = {
            "op": "records.create",
            "key": f"agent_trip_{len(seen)}",
            "type_key": "trip",
            "data": {"title": "Sea", "who": who},
        }
        return {"summary": "Trip", "reply": f"Added for {robin}.", "operations": [operation]}

    with provider([saying(robin)], seen):
        done = run_turn(home, "Add a trip to the sea for Robin", "turn-names-1")
    assert done["message"] == "Added for Robin."
    sent = json.loads(json.loads(seen[0][1])["messages"][1]["content"])["application_context"]["members"]
    assert sent == [{"name": f"member_{home.pk}", "you": True}, {"name": robin, "called": "Robin"}]
    with provider([saying(robin)], seen):
        run_turn(home, "Add one more trip to the sea", "turn-names-2")
    assert "Robin" not in seen[1][1] and "Zerelda" not in seen[0][1] + seen[1][1]
