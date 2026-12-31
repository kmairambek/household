"""Sign-in for outside assistants: a small OAuth 2.1 server for the one resource this app offers, /mcp.

Clients register themselves without leaving a trace here: the identifier they receive is their signed
registration. Access is short, renewed with a rotating token, and always tied to one membership.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlparse

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http.request import split_domain_port, validate_host
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django_bolt import Request
from django_bolt.middleware import rate_limit
from django_bolt.responses import JSON as JSONResponse
from pydantic import Field

from household_sdk.contracts import Contract

from .accounts import key_hash, require_owner
from .kernel import KernelError, adult, fail, transaction_actor
from .models import APIToken, ConnectionCode

SCOPES = ("read", "write")
CLIENT = "household.connect.client"
ACCESS = timedelta(hours=1)
RENEW = timedelta(days=90)
CODE = timedelta(minutes=5)
RETRY = timedelta(minutes=2)
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def origin(request):
    """This server's own address, as the person or program reached it."""
    host = request.META.get("HTTP_HOST", "")
    if not validate_host(split_domain_port(host)[0], settings.ALLOWED_HOSTS or ["localhost", "127.0.0.1"]):
        fail("invalid_host", "Unknown host", 400)
    secure = request.META.get("HTTP_X_FORWARDED_PROTO", "") == "https"
    return ("https://" if secure else "http://") + host


def resource_metadata(request):
    base = origin(request)
    return {
        "resource": base + "/mcp",
        "authorization_servers": [base],
        "scopes_supported": list(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Household",
    }


def server_metadata(request):
    base = origin(request)
    return {
        "issuer": base,
        "authorization_endpoint": base + "/connect",
        "token_endpoint": base + "/api/connect/token",
        "registration_endpoint": base + "/api/connect/register",
        "revocation_endpoint": base + "/api/connect/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(SCOPES),
        "authorization_response_iss_parameter_supported": True,
    }


class OAuthError(Exception):
    def __init__(self, code, description, status=400):
        self.code, self.description, self.status = code, description, status
        super().__init__(description)

    def response(self):
        return JSONResponse(
            {"error": self.code, "error_description": self.description}, status_code=self.status
        )


def valid_redirect(value):
    if not isinstance(value, str) or len(value) > 500 or re.search(r"[\s\\]", value):
        return False
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError:
        return False
    if not parsed.hostname or parsed.fragment or parsed.username or parsed.password:
        return False
    return parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK)


def same_redirect(asked, registered):
    """Exact, except that a program on the person's own computer picks a free port each time."""
    if asked == registered:
        return True
    a, b = urlparse(asked), urlparse(registered)
    return (
        a.scheme == b.scheme == "http"
        and a.hostname == b.hostname
        and a.hostname in LOOPBACK
        and (a.path, a.query) == (b.path, b.query)
    )


def register_client(raw):
    try:
        data = json.loads(raw)
        redirects = data["redirect_uris"]
        name = " ".join(str(data.get("client_name") or "").split())[:80]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise OAuthError("invalid_client_metadata", "redirect_uris is required") from None
    if not isinstance(redirects, list) or not 1 <= len(redirects) <= 5:
        raise OAuthError("invalid_redirect_uri", "Register between one and five redirect addresses")
    if not all(valid_redirect(uri) for uri in redirects):
        raise OAuthError("invalid_redirect_uri", "Redirect addresses need HTTPS, or HTTP on this computer")
    name = name or urlparse(redirects[0]).hostname
    return {
        "client_id": signing.dumps(
            {"n": name, "r": redirects, "i": secrets.token_urlsafe(6)}, salt=CLIENT, compress=True
        ),
        "client_id_issued_at": int(timezone.now().timestamp()),
        "client_name": name,
        "redirect_uris": redirects,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": " ".join(SCOPES),
    }


def known_client(client_id):
    try:
        data = signing.loads(str(client_id or "")[:4000], salt=CLIENT)
        return {"name": data["n"], "redirects": data["r"]}
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None


class ConnectInput(Contract):
    """The question an outside assistant sends the person's browser with."""

    client_id: str = Field(max_length=4000)
    redirect_uri: str = Field(max_length=500)
    response_type: str = Field(default="", max_length=20)
    code_challenge: str = Field(default="", max_length=128)
    code_challenge_method: str = Field(default="", max_length=10)
    scope: str = Field(default="", max_length=200)
    state: str = Field(default="", max_length=2000)
    resource: str = Field(default="", max_length=500)


class ConnectAnswer(ConnectInput):
    allow: bool
    allow_changes: bool = False
    # An owner may open this door for the whole household while answering.
    enable: bool = False


def check_question(data, base):
    client = known_client(data.client_id)
    if not client or not any(same_redirect(data.redirect_uri, uri) for uri in client["redirects"]):
        fail("connect_invalid", "This connection request is not valid. Start again in the other app", 422)
    problem = ""
    if data.response_type != "code":
        problem = "unsupported_response_type"
    elif data.code_challenge_method != "S256" or not re.fullmatch(r"[\w-]{43}", data.code_challenge):
        problem = "invalid_request"
    elif data.resource and data.resource.rstrip("/") not in (base, base + "/mcp"):
        problem = "invalid_target"
    return client, problem


def wanted_scopes(data):
    """An assistant that asks for nothing in particular is offered both; the person decides."""
    asked = [scope for scope in SCOPES if scope in data.scope.split()]
    return asked or list(SCOPES)


def back(data, base, **values):
    query = {**values, **({"state": data.state} if data.state else {}), "iss": base}
    joiner = "&" if urlparse(data.redirect_uri).query else "?"
    return data.redirect_uri + joiner + urlencode(query)


@transaction.atomic
def question(actor, data, base):
    home, actor = transaction_actor(actor)
    client, problem = check_question(data, base)
    return {
        "client": client["name"],
        "goes_to": urlparse(data.redirect_uri).hostname,
        "on_this_computer": urlparse(data.redirect_uri).hostname in LOOPBACK,
        "scopes": wanted_scopes(data),
        "household": home.name,
        "member": actor.user.first_name or actor.user.username,
        "role": actor.role,
        "allowed": adult(actor),
        "enabled": home.outside_assistants,
        "problem": problem,
    }


@transaction.atomic
def answer(actor, data, base):
    home, actor = transaction_actor(actor)
    client, problem = check_question(data, base)
    if problem:
        return back(data, base, error=problem)
    if not data.allow:
        return back(data, base, error="access_denied")
    if not adult(actor):
        fail("forbidden", "An adult membership is required to connect an assistant", 403)
    if not home.outside_assistants:
        if not data.enable:
            fail("assistants_off", "The household owner has not allowed outside assistants", 403)
        require_owner(actor)
        home.outside_assistants = True
        home.save(update_fields=["outside_assistants"])
    scopes = [s for s in wanted_scopes(data) if s == "read" or data.allow_changes]
    code = "hhc_" + secrets.token_urlsafe(32)
    ConnectionCode.objects.filter(expires_at__lt=timezone.now()).delete()
    ConnectionCode.objects.create(
        code_hash=key_hash(code),
        member=actor,
        client_hash=key_hash(data.client_id),
        client_name=client["name"],
        redirect_uri=data.redirect_uri,
        challenge=data.code_challenge,
        # Changing something always needs reading it first.
        scopes=sorted({"read", *scopes}),
        expires_at=timezone.now() + CODE,
    )
    return back(data, base, code=code)


def issue(token):
    """A new pair. The previous renewal token keeps working briefly, in case this reply is lost."""
    access, refresh, now = (
        "hh_" + secrets.token_urlsafe(32),
        "hhr_" + secrets.token_urlsafe(32),
        timezone.now(),
    )
    token.previous_refresh_hash = token.refresh_hash or ""
    token.key_hash, token.prefix, token.refresh_hash = key_hash(access), access[:11], key_hash(refresh)
    token.expires_at, token.renew_until, token.refreshed_at = now + ACCESS, now + RENEW, now
    token.save()
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": int(ACCESS.total_seconds()),
        "refresh_token": refresh,
        "scope": " ".join(token.scopes),
    }


def live_member(member):
    """The person as they are now. A connection never outlives the membership or the owner's permission."""
    try:
        home, actor = transaction_actor(member)
    except KernelError:
        raise OAuthError("invalid_grant", "This membership is no longer active") from None
    if not adult(actor) or not home.outside_assistants:
        raise OAuthError("invalid_grant", "This household no longer allows the connection")
    return actor


def token_answer(raw, base):
    values = {key: items[0] for key, items in parse_qs(raw.decode("utf-8", "replace")).items()}
    if values.get("resource") and values["resource"].rstrip("/") not in (base, base + "/mcp"):
        raise OAuthError("invalid_target", "This server only gives access to its own address")
    if values.get("grant_type") == "authorization_code":
        return exchange(values)
    if values.get("grant_type") == "refresh_token":
        return renew(values)
    raise OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token")


def exchange(values):
    refused = OAuthError("invalid_grant", "This code is invalid, used or expired")
    hashed = key_hash(values.get("code", ""))
    first = ConnectionCode.objects.select_related("member").filter(code_hash=hashed).first()
    if first is None:
        raise refused
    reused = False
    with transaction.atomic():
        actor = live_member(first.member)
        code = ConnectionCode.objects.select_for_update().filter(code_hash=hashed).first()
        if code is None or code.expires_at <= timezone.now():
            raise refused
        if code.token_id:
            # Somebody has this code twice. Close what the first use opened.
            APIToken.objects.filter(pk=code.token_id, revoked_at=None).update(revoked_at=timezone.now())
            reused = True
        else:
            verifier = values.get("code_verifier", "")
            made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if (
                not hmac.compare_digest(made, code.challenge)
                or key_hash(values.get("client_id", "")) != code.client_hash
                or values.get("redirect_uri", code.redirect_uri) != code.redirect_uri
            ):
                raise refused
            live = APIToken.objects.filter(member=actor, revoked_at=None, renew_until__gt=timezone.now())
            if live.count() >= 20:
                raise OAuthError("invalid_grant", "Disconnect another assistant first")
            token = APIToken(
                member=actor,
                label=code.client_name,
                client_name=code.client_name,
                client_hash=code.client_hash,
                scopes=code.scopes,
            )
            result = issue(token)
            code.token = token
            code.save(update_fields=["token"])
    if reused:
        raise refused
    return result


def renew(values):
    refused = OAuthError("invalid_grant", "Connect again")
    given = values.get("refresh_token", "")
    hashed = key_hash(given)
    first = given and (
        APIToken.objects.select_related("member").filter(refresh_hash=hashed).first()
        or APIToken.objects.select_related("member").filter(previous_refresh_hash=hashed).first()
    )
    if not first:
        raise refused
    stolen = False
    with transaction.atomic():
        live_member(first.member)
        token = APIToken.objects.select_for_update().filter(pk=first.pk).first()
        if (
            token is None
            or token.revoked_at
            or token.renew_until <= timezone.now()
            or key_hash(values.get("client_id", "")) != token.client_hash
        ):
            raise refused
        if token.refresh_hash != hashed:
            if token.previous_refresh_hash != hashed or token.refreshed_at < timezone.now() - RETRY:
                stolen = True
                token.revoked_at = timezone.now()
                token.save(update_fields=["revoked_at"])
        if not stolen:
            result = issue(token)
    if stolen:
        raise refused
    return result


def revoke(raw):
    """Always the same answer, so nobody learns which tokens exist."""
    values = {key: items[0] for key, items in parse_qs(raw.decode("utf-8", "replace")).items()}
    hashed = key_hash(values.get("token", ""))
    for field in ("key_hash", "refresh_hash"):
        APIToken.objects.filter(**{field: hashed}, revoked_at=None).exclude(client_name="").update(
            revoked_at=timezone.now()
        )


def register_connect_routes(api, db_endpoint):
    from .api import actor_for

    def oauth(work):
        try:
            return JSONResponse(work())
        except OAuthError as error:
            return error.response()

    @api.get("/.well-known/oauth-protected-resource")
    @db_endpoint
    def protected_resource(request: Request):
        return resource_metadata(request)

    @api.get("/.well-known/oauth-protected-resource/mcp")
    @db_endpoint
    def protected_resource_path(request: Request):
        return resource_metadata(request)

    @api.get("/.well-known/oauth-authorization-server")
    @db_endpoint
    def authorization_server(request: Request):
        return server_metadata(request)

    @api.post("/api/connect/register")
    @csrf_exempt
    @rate_limit(rps=5, burst=30)
    @db_endpoint
    def register(request: Request):
        try:
            return JSONResponse(register_client(request.body), status_code=201)
        except OAuthError as error:
            return error.response()

    @api.post("/api/connect/token")
    @csrf_exempt
    @rate_limit(rps=5, burst=20)
    @db_endpoint
    def token(request: Request):
        return oauth(lambda: token_answer(request.body, origin(request)))

    @api.post("/api/connect/revoke")
    @csrf_exempt
    @rate_limit(rps=5, burst=20)
    @db_endpoint
    def revoke_token(request: Request):
        revoke(request.body)
        return {}

    @api.post("/api/connect/question")
    @db_endpoint
    def ask(request: Request):
        data = ConnectInput.model_validate_json(request.body)
        return question(actor_for(request), data, origin(request))

    @api.post("/api/connect/answer")
    @db_endpoint
    def reply(request: Request):
        data = ConnectAnswer.model_validate_json(request.body)
        return {"redirect": answer(actor_for(request), data, origin(request))}
