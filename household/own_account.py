"""Use a person's own ChatGPT plan as their model, through OpenAI's flow for open-source apps.

The browser returns to a loopback address, as that flow requires. On the computer that runs the app it
arrives by itself. Anywhere else the person pastes the address their browser ended on.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4

import httpx
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from .crypto import seal, unseal
from .kernel import KernelError, fail, transaction_actor
from .models import Member, ProviderAccount

BOX = "household.provider.account.v1"
REGISTER = "dynamic_agent_client"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
NEEDED = "chatgpt.tokens.use.direct"
CALLBACK = "/api/agent/account/callback"
STATE = "household.provider.state"
WAIT = 900


def host():
    return urlparse(settings.CHATGPT_API_URL).netloc


def account_of(actor):
    return ProviderAccount.objects.filter(household_id=actor.household_id, member=actor).first()


@transaction.atomic
def connected(actor):
    _, actor = transaction_actor(actor)
    account = account_of(actor)
    return account if account and account.tokens_encrypted and account.model else None


def client(timeout=20):
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=5), follow_redirects=False, trust_env=False)


@transaction.atomic
def start(actor, port):
    """The address where the person signs in. Nothing is stored in the page except that address."""
    from .agent import own_account_allowed

    _, actor = transaction_actor(actor)
    if not own_account_allowed(actor.household):
        fail("cloud_disabled", "The household owner has not allowed cloud models", 403)
    account = account_of(actor) or ProviderAccount(
        household_id=actor.household_id, member=actor, host_id="urn:uuid:" + str(uuid4())
    )
    verifier, nonce = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    redirect = f"http://127.0.0.1:{port}{CALLBACK}"
    account.pending_encrypted = seal(BOX, {"verifier": verifier, "nonce": nonce, "redirect": redirect})
    account.save()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {
        "client_id": account.client_id or REGISTER,
        "ext_agent_host_id": account.host_id,
        "response_type": "code",
        "redirect_uri": redirect,
        "scope": SCOPES,
        "resource": settings.CHATGPT_API_URL,
        "state": signing.dumps(
            [str(actor.household_id), actor.pk, hashlib.sha256(nonce.encode()).hexdigest()], salt=STATE
        ),
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if not account.client_id:
        query["agent_name_hint"] = "Household"
    return {
        "url": settings.CHATGPT_AUTH_URL + "/api/accounts/authorize?" + urlencode(query),
        "returns_to": redirect,
    }


def finish_address(actor, address):
    """The address a person copied after signing in on a device that is not this server."""
    parsed = urlparse(address.strip())
    if parsed.path != CALLBACK:
        fail("account_address", "Copy the whole address your browser ended on", 422)
    return finish({key: values[0] for key, values in parse_qs(parsed.query).items()}, actor)


def finish(values, actor=None):
    try:
        home_id, member_id, nonce_hash = signing.loads(values.get("state", ""), salt=STATE, max_age=WAIT)
    except (signing.BadSignature, ValueError, TypeError):
        fail("account_expired", "This sign-in expired. Start again", 409)
    if actor is not None and (actor.pk != member_id or str(actor.household_id) != home_id):
        fail("account_expired", "This sign-in belongs to another person. Start again", 409)
    if values.get("error") or not values.get("code"):
        fail("account_declined", "The provider did not allow this connection", 409)
    member = Member.objects.filter(pk=member_id, household_id=home_id).first()
    if member is None:
        fail("account_expired", "This sign-in expired. Start again", 409)
    with transaction.atomic():
        _, member = transaction_actor(member)
        account = account_of(member)
        pending = unseal(BOX, account.pending_encrypted) if account and account.pending_encrypted else None
        if not pending or not hmac.compare_digest(
            hashlib.sha256(pending["nonce"].encode()).hexdigest(), nonce_hash
        ):
            fail("account_expired", "This sign-in expired. Start again", 409)
        client_id = values.get("client_id") or account.client_id
        if not client_id or (account.client_id and client_id != account.client_id):
            fail("account_declined", "The provider returned a different registration", 409)
        # One use, whatever happens next.
        account.pending_encrypted = ""
        account.save(update_fields=["pending_encrypted"])
    tokens = token_request(
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": values["code"],
            "code_verifier": pending["verifier"],
            "redirect_uri": pending["redirect"],
            "resource": settings.CHATGPT_API_URL,
        }
    )
    if NEEDED not in str(tokens.get("scope", "")).split():
        fail("account_declined", "The provider did not allow this app to use your plan", 409)
    offered = list_models(tokens["access_token"])
    with transaction.atomic():
        _, member = transaction_actor(member)
        account = ProviderAccount.objects.select_for_update().get(member=member)
        account.client_id, account.models_offered = client_id, offered
        account.model = (
            account.model
            if account.model in [m["id"] for m in offered]
            else (offered or [{"id": ""}])[0]["id"]
        )
        store(account, tokens)
    return snapshot(member)


def token_request(data):
    try:
        with client() as http:
            response = http.post(settings.CHATGPT_AUTH_URL + "/api/accounts/oauth/token", data=data)
            result = response.json()
    except (httpx.HTTPError, ValueError):
        fail("account_unavailable", "The provider could not be reached. Try again", 503)
    if response.status_code != 200 or not result.get("access_token"):
        fail("account_expired", "The provider asks you to sign in again", 409)
    return result


def store(account, tokens):
    previous = unseal(BOX, account.tokens_encrypted) if account.tokens_encrypted else None
    account.tokens_encrypted = seal(
        BOX,
        {
            "access": tokens["access_token"],
            "refresh": tokens.get("refresh_token") or (previous or {}).get("refresh", ""),
        },
    )
    account.expires_at = timezone.now() + timedelta(seconds=min(int(tokens.get("expires_in") or 3600), 86400))
    account.save()


def list_models(access):
    try:
        with client() as http:
            response = http.get(
                settings.CHATGPT_API_URL + "/models", headers={"Authorization": f"Bearer {access}"}
            )
            response.raise_for_status()
            items = response.json().get("models", [])
    except (httpx.HTTPError, ValueError):
        fail("account_unavailable", "The provider could not list its models. Try again", 503)
    return [
        {"id": str(m["slug"])[:120], "label": str(m.get("display_name") or m["slug"])[:120]}
        for m in items
        if isinstance(m, dict) and m.get("slug") and m.get("visibility") == "list"
    ][:50]


@transaction.atomic
def current_tokens(actor):
    _, actor = transaction_actor(actor)
    account = account_of(actor)
    tokens = unseal(BOX, account.tokens_encrypted) if account and account.tokens_encrypted else None
    if not tokens:
        fail("account_expired", "Connect your account again", 409)
    return account, tokens


def access_token(actor):
    """A current token. No household lock is held while the provider is asked for a new one."""
    account, tokens = current_tokens(actor)
    if account.expires_at > timezone.now() + timedelta(minutes=2):
        return tokens["access"]
    try:
        renewed = token_request(
            {
                "grant_type": "refresh_token",
                "client_id": account.client_id,
                "refresh_token": tokens["refresh"],
                "resource": settings.CHATGPT_API_URL,
            }
        )
    except KernelError:
        # Another request may have renewed it a moment earlier.
        latest, other = current_tokens(actor)
        if other["access"] != tokens["access"] and latest.expires_at > timezone.now():
            return other["access"]
        raise
    with transaction.atomic():
        latest, _ = current_tokens(actor)
        store(latest, renewed)
    return renewed["access_token"]


def request_body(messages, model):
    """The exact request. This flow takes instructions apart from messages and refuses tuning options."""
    return json.dumps(
        {
            "model": model,
            "instructions": "\n\n".join(m["content"] for m in messages if m["role"] == "system"),
            "input": [
                {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
            ],
            "store": False,
            "stream": True,
        },
        ensure_ascii=False,
    )


REFUSED = {
    "subscription_sharing_user_not_eligible": "Your plan does not include use in other apps",
    "subscription_sharing_usage_limit_exceeded": "You reached the limit your plan allows for other apps",
    "subscription_sharing_unsupported_capability": "Your plan does not support this request",
    "subscription_sharing_invalid_user": "Connect your account again",
}


def send(actor, body, timeout):
    """Read the reply as it streams. Only a completed response counts."""
    token = access_token(actor)
    deadline = time.monotonic() + timeout
    text, size, completed = [], 0, False
    with client(timeout) as http:
        with http.stream(
            "POST",
            settings.CHATGPT_API_URL + "/responses",
            content=body.encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        ) as response:
            if response.status_code != 200:
                response.read()
                try:
                    code = (response.json().get("error") or {}).get("code") or ""
                except (ValueError, AttributeError):
                    code = ""
                fail("account_refused", REFUSED.get(code, "The provider refused this request"), 502)
            for line in response.iter_lines():
                if time.monotonic() > deadline:
                    fail("provider_timeout", "Provider response exceeded its elapsed time budget", 504)
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    size += len(event.get("delta", ""))
                    if size > 262144:
                        fail("provider_budget", "Provider response exceeded the size limit", 502)
                    text.append(event.get("delta", ""))
                elif kind == "response.completed":
                    completed = True
                    break
                elif kind in ("response.failed", "response.incomplete", "error"):
                    break
    if not completed:
        fail("provider_error", "The model did not finish its reply. Nothing was applied", 502)
    return "".join(text)


@transaction.atomic
def snapshot(actor):
    _, actor = transaction_actor(actor)
    account = connected(actor)
    return {
        "connected": bool(account),
        "model": account.model if account else "",
        "models": account.models_offered if account else [],
    }


@transaction.atomic
def choose_model(actor, model):
    _, actor = transaction_actor(actor)
    account = connected(actor)
    if not account or model not in [m["id"] for m in account.models_offered]:
        fail("invalid_model", "Choose a model your account offers", 422)
    account.model = model
    account.save(update_fields=["model"])


def disconnect(actor):
    """Forget the tokens first. Telling the provider is a courtesy that may fail."""
    with transaction.atomic():
        _, actor = transaction_actor(actor)
        account = account_of(actor)
        tokens = unseal(BOX, account.tokens_encrypted) if account and account.tokens_encrypted else None
        client_id = account.client_id if account else ""
        ProviderAccount.objects.filter(member=actor).delete()
        if actor.ai_mode == "account":
            actor.ai_mode = "off"
            actor.save(update_fields=["ai_mode"])
    if tokens and tokens.get("refresh"):
        try:
            with client(5) as http:
                found = http.get(settings.CHATGPT_AUTH_URL + "/.well-known/openid-configuration").json()
                address = str(found.get("revocation_endpoint", ""))
                if address.startswith(settings.CHATGPT_AUTH_URL + "/"):
                    http.post(
                        address,
                        data={
                            "token": tokens["refresh"],
                            "token_type_hint": "refresh_token",
                            "client_id": client_id,
                        },
                    )
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
