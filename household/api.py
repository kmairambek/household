import time
from uuid import UUID

from django.conf import settings
from django.contrib.auth import (
    authenticate,
    get_user_model,
)
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connection, transaction
from django.middleware.csrf import get_token
from django_bolt import BoltAPI, Request, Response
from django_bolt.exceptions import HTTPException
from django_bolt.middleware import rate_limit
from django_bolt.responses import JSON as JSONResponse
from pydantic import Field, ValidationError

from household_sdk.contracts import ChangeRequest, Contract, Key, ReadQuery, UndoRequest

from . import first_visit
from .agent import provider_info, run_turn
from .auth_security import clear_budget, login_budget, registration_budget
from .db import db_endpoint, run_db
from .kernel import KernelError, describe, execute, fail, query_rows, receipt, transaction_actor, undo
from .localization import HomeChoices, client_config, preferences_for, resolve_locale
from .models import ChangeSet, Member, Notification
from .observability import (
    CONTEXT,
    bind_actor,
    capture_error,
    internal_metrics_allowed,
    metrics_text,
    observe_request,
    request_context,
)
from .telegram_messages import message
from .workflows import finish, notifications


class APIBoundary:
    def __init__(self, get_response):
        self.get_response = get_response

    async def __call__(self, request):
        started = time.monotonic()
        context = request_context(request, api._routes)
        token = CONTEXT.set(context)
        try:
            try:
                limit = 262144
                if request.path == "/api/agent/transcribe":
                    limit = 8 * 1024 * 1024
                elif request.path.startswith("/api/files/uploads/") and request.path.endswith("/parts"):
                    limit = 5 * 1024 * 1024
                elif request.path == "/api/data/import":
                    limit = 8 * 1024 * 1024
                if len(request.body) > limit:
                    fail("body_too_large", "Request body exceeds this endpoint's size limit", 413)
                response = await self.get_response(request)
            except KernelError as exc:
                response = JSONResponse(
                    {"error": {"code": exc.code, "message": exc.message, "params": exc.params}},
                    status_code=exc.status,
                )
            except ValidationError:
                response = JSONResponse(
                    {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request does not match household.v1",
                            "params": {},
                        }
                    },
                    status_code=422,
                )
            except HTTPException as exc:
                response = JSONResponse(
                    {
                        "error": {
                            "code": "request_rejected",
                            "message": "The request was rejected",
                            "params": {},
                        }
                    },
                    status_code=exc.status_code,
                )
            except Exception as exc:
                capture_error(exc)
                response = JSONResponse(
                    {
                        "error": {
                            "code": "internal_error",
                            "message": "The request could not be completed",
                            "params": {},
                        }
                    },
                    status_code=500,
                )
            # A file states its own rules, see attachments.show_file.
            shown = request.method == "GET" and request.path.startswith("/api/files/")
            if not shown or response.status_code >= 400:
                response.headers["Cache-Control"] = "no-store"
                response.headers["X-Frame-Options"] = "DENY"
            if request.path == "/api/auth/logout":
                # Pictures seen in this browser do not stay behind on its disk.
                response.headers["Clear-Site-Data"] = '"cache"'
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Request-ID"] = context["request_id"]
            observe_request(context, response.status_code, time.monotonic() - started)
            return response
        finally:
            CONTEXT.reset(token)


api = BoltAPI(django_middleware=True, middleware=[APIBoundary], enable_logging=False)


class LoginInput(Contract):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=200)


class RegisterInput(LoginInput, HomeChoices):
    username: str = Field(min_length=1, max_length=150, pattern=r"^[\w.@+-]+$")
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    household_name: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"\S")
    invite_token: str | None = Field(default=None, min_length=32, max_length=200)
    # Only for the very first account of an installation, see first_visit.
    setup_code: str | None = Field(default=None, max_length=40)


class AgentInput(Contract):
    message: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=8, max_length=90, pattern=r"^[A-Za-z0-9_:-]+$")
    current_page_key: Key | None = None
    # The one request the person has read and agreed to send, and whether that covers the rest of this turn.
    approve_request: UUID | None = None
    approve_rest: bool = False
    # The question this message answers, as it was shown to the person.
    answers: UUID | None = None


def device_of(request):
    """The Telegram device this request comes from. A browser sends its cookie with every picture."""
    from .accounts import session_digest
    from .models import DeviceSession
    from .telegram_auth import ChannelSession

    if not isinstance(request.session, ChannelSession):
        return None
    return DeviceSession.objects.values_list("pk", flat=True).get(key_hash=session_digest(request))


def actor_for(request):
    from .accounts import user_for

    user = user_for(request)
    members = Member.objects.select_related("user", "household").filter(
        user=user, is_active=True, household__deleted_at__isnull=True
    )
    active = request.session.get("active_household_id")
    actor = members.filter(household_id=active).first() if active else None
    if actor is None:
        actor = members.order_by("id").first()
    if not actor:
        fail("no_household", "Create or join a household to continue", 403)
    # Read polling must not resave an old session snapshot over a concurrent switch.
    if active != str(actor.household_id):
        request.session["active_household_id"] = str(actor.household_id)
    expected_household = request.META.get("HTTP_X_HOUSEHOLD_ID")
    if expected_household and expected_household != str(actor.household_id):
        fail("household_changed", "The active household changed. Refresh before continuing.", 409)
    actor.device = device_of(request)
    bind_actor(actor)
    return actor


def start_session(request, user):
    from .accounts import remember_session, session_digest
    from .telegram_auth import ChannelSession

    if isinstance(request.session, ChannelSession):
        fail("telegram_session_required", "Use Telegram to sign in on this surface", 400)

    previous_digest = session_digest(request)
    django_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    remember_session(request, user, previous_digest)


@api.get("/api/health")
@db_endpoint
def health():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    first_visit.greet()
    return {"status": "ok", "protocol": "household.v1"}


@api.get("/api/metrics")
@db_endpoint
def metrics(request: Request):
    if request.path != "/api/metrics":
        fail("not_found", "Route not found", 404)
    if not internal_metrics_allowed(request):
        fail("forbidden", "Metrics are available only on the internal network", 403)
    return Response(content=metrics_text(), media_type="text/plain; version=0.0.4; charset=utf-8")


@api.get("/api/auth/session")
@db_endpoint
def session(request: Request):
    from .accounts import account_snapshot, user_for
    from .telegram_auth import ChannelSession

    csrf = "" if isinstance(request.session, ChannelSession) else get_token(request)
    try:
        user_for(request)
    except KernelError:
        if new := first_visit.needed():
            first_visit.announce()
        return {
            "authenticated": False,
            "first_visit": new,
            "registration_enabled": settings.HOUSEHOLD_REGISTRATION,
            "config": client_config(request),
            "resolved_locale": resolve_locale(request=request),
            "csrf_token": csrf,
        }
    account = account_snapshot(request)
    actor = (
        Member.objects.select_related("user")
        .filter(user=request.user, household_id=account["active_household_id"], is_active=True)
        .first()
    )
    return {
        "authenticated": True,
        "registration_enabled": settings.HOUSEHOLD_REGISTRATION,
        "csrf_token": csrf,
        "needs_household": actor is None,
        "has_password": request.user.has_usable_password(),
        "telegram": account["telegram"],
        "config": client_config(request, actor),
        "preferences": preferences_for(request.user),
        "resolved_locale": resolve_locale(actor, request=request),
        "member": {"id": actor.id, "name": actor.user.first_name or actor.user.username, "role": actor.role}
        if actor
        else None,
    }


@api.post("/api/auth/login")
@rate_limit(rps=0.5, burst=5)
@db_endpoint
def login(request: Request):
    data = LoginInput.model_validate_json(request.body)
    budget = login_budget(request, data.username)
    user = authenticate(username=data.username, password=data.password)
    if not user:
        fail("invalid_credentials", "Username or password is incorrect", 401)
    clear_budget(budget)
    start_session(request, user)
    return {"authenticated": True}


@api.post("/api/auth/register")
@rate_limit(rps=0.1, burst=3)
@db_endpoint
def register(request: Request):
    from .accounts import accept_invite, create_household

    data = RegisterInput.model_validate_json(request.body)
    first = first_visit.needed()
    if not settings.HOUSEHOLD_REGISTRATION and not data.invite_token and not first:
        fail("registration_closed", "Registration is disabled on this installation", 403)
    if not data.invite_token and not data.household_name:
        fail("household_required", "Provide a household name or invitation token", 422)
    registration_budget(request)
    if first:
        first_visit.check(data.setup_code)
    basics = data.basics()
    # Whoever has read the server's log runs the server.
    user = get_user_model()(username=data.username, first_name=data.name, is_staff=first)
    try:
        validate_password(data.password, user)
    except DjangoValidationError as exc:
        fail("weak_password", " ".join(exc.messages))
    try:
        with transaction.atomic():
            if first:
                first_visit.claim()
            user.set_password(data.password)
            user.save()
            if data.invite_token:
                actor = accept_invite(user, data.invite_token)
            else:
                actor = create_household(user, data.household_name.strip(), basics)
    except IntegrityError:
        fail("registration_failed", "That username is unavailable", 409)
    start_session(request, user)
    request.session["active_household_id"] = str(actor.household_id)
    return {"authenticated": True}


@api.post("/api/auth/logout")
@db_endpoint
def logout(request: Request):
    from .accounts import revoke_device_sessions, session_digest
    from .models import DeviceSession

    digest = session_digest(request)
    if digest:
        device = DeviceSession.objects.select_related("user").filter(key_hash=digest).first()
        if device:
            revoke_device_sessions(device.user, DeviceSession.objects.filter(pk=device.pk))
    django_logout(request)
    return {"authenticated": False}


@api.get("/api/state")
@db_endpoint
def state(request: Request):
    actor = actor_for(request)
    result = describe(actor)
    result["agent"] = provider_info(actor)
    result["files"] = file_limits()
    return result


@api.get("/api/schema")
@db_endpoint
def schema(request: Request):
    actor_for(request)
    return ChangeRequest.model_json_schema()


@api.post("/api/changes")
@rate_limit(rps=3, burst=10)
@db_endpoint
def apply(request: Request):
    data = ChangeRequest.model_validate_json(request.body)
    return execute(actor_for(request), data)


@api.post("/api/query")
@db_endpoint
def query(request: Request):
    data = ReadQuery.model_validate_json(request.body)
    with transaction.atomic():
        _, actor = transaction_actor(actor_for(request))
        return query_rows(actor, data)


@api.get("/api/history")
@db_endpoint
@transaction.atomic
def history(request: Request):
    from .kernel import undoable

    _, actor = transaction_actor(actor_for(request))
    recent = list(
        ChangeSet.objects.select_related("actor")
        .filter(household_id=actor.household_id, actor=actor)
        .order_by("-version")[:50]
    )
    allowed = undoable(actor, recent)
    # No historical payloads or other members' summaries cross the read boundary.
    return {"items": [{**receipt(c), "can_undo": c.id in allowed} for c in recent]}


@api.post("/api/changes/{change_id}/undo")
@db_endpoint
def revert(request: Request, change_id: UUID):
    data = UndoRequest.model_validate_json(request.body)
    return undo(actor_for(request), change_id, data)


@api.get("/api/notifications")
@db_endpoint
def inbox(request: Request):
    with transaction.atomic():
        _, actor = transaction_actor(actor_for(request))
        return {"items": notifications(actor)}


@api.post("/api/notifications/{notification_id}/read")
@db_endpoint
@transaction.atomic
def read_notification(request: Request, notification_id: int):
    _, actor = transaction_actor(actor_for(request))
    if not Notification.objects.filter(
        pk=notification_id, recipient=actor, household_id=actor.household_id
    ).update(read=True):
        fail("not_found", "Notification not found", 404)
    return {"ok": True}


@api.post("/api/notifications/{notification_id}/done")
@db_endpoint
@transaction.atomic
def finish_notification(request: Request, notification_id: int):
    _, actor = transaction_actor(actor_for(request))
    return finish(actor, notification_id, message("reminder_done", locale=resolve_locale(actor)))


@api.post("/api/agent/turn")
@rate_limit(rps=0.1, burst=2)
async def agent_turn(request: Request):
    data = AgentInput.model_validate_json(request.body)
    actor = await run_db(actor_for, request)
    device_session_id = await run_db(turn_device, request, actor)
    locale = await run_db(resolve_locale, actor, requested=request.META.get("HTTP_X_HOUSEHOLD_LOCALE", ""))
    return await run_db(
        run_turn,
        actor,
        data.message,
        data.idempotency_key,
        locale=locale,
        device_session_id=device_session_id,
        current_page_key=data.current_page_key,
        approve_request=data.approve_request,
        approve_rest=data.approve_rest,
        answers=data.answers,
    )


def turn_device(request, actor):
    from .accounts import session_digest
    from .models import DeviceSession

    device = DeviceSession.objects.filter(key_hash=session_digest(request), user_id=actor.user_id).first()
    if device is None:
        fail("session_revoked", "Sign in again before starting an assistant turn", 401)
    return device.pk


from .accounts import register_account_routes  # noqa: E402

register_account_routes(api, db_endpoint)

from .integrations import register_integration_routes  # noqa: E402

register_integration_routes(api, db_endpoint)

from .connect import register_connect_routes  # noqa: E402
from .mcp import register_mcp_routes  # noqa: E402

register_connect_routes(api, db_endpoint)
register_mcp_routes(api, db_endpoint)

from .agent_api import register_agent_routes  # noqa: E402

register_agent_routes(api, db_endpoint)

from .speech import register_speech_routes  # noqa: E402

register_speech_routes(api, db_endpoint)

from .passkeys import register_passkey_routes  # noqa: E402

register_passkey_routes(api, db_endpoint)

from .attachments import limits as file_limits  # noqa: E402
from .attachments import register_attachment_routes  # noqa: E402
from .data_tools import register_data_routes  # noqa: E402

register_data_routes(api, db_endpoint)
register_attachment_routes(api, db_endpoint)

from .lifecycle import register_lifecycle_routes  # noqa: E402

register_lifecycle_routes(api, db_endpoint)

from .installation import register_installation_routes  # noqa: E402

register_installation_routes(api, db_endpoint)

from .telegram_api import register_telegram_routes  # noqa: E402
from .telegram_deliveries import register_telegram_connection_routes  # noqa: E402

register_telegram_routes(api, db_endpoint)
register_telegram_connection_routes(api, db_endpoint)

from .telegram_bot import register_telegram_bot_routes  # noqa: E402

register_telegram_bot_routes(api, db_endpoint)

from .template_catalog import register_template_routes  # noqa: E402

register_template_routes(api, db_endpoint)
