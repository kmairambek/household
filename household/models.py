import uuid

from django.conf import settings
from django.db import models
from django.db.models.fields.json import KeyTransform


class Household(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    version = models.PositiveBigIntegerField(default=0)
    cloud_enabled = models.BooleanField(default=False)
    cloud_records_enabled = models.BooleanField(default=False)
    ai_provider = models.CharField(max_length=20, default="inherit")
    ai_model = models.CharField(max_length=120, blank=True)
    # People may connect an outside assistant, such as Claude or ChatGPT, to their own membership.
    outside_assistants = models.BooleanField(default=False)
    locale = models.CharField(max_length=12, default="en")
    timezone = models.CharField(max_length=64, default="UTC")
    currency = models.CharField(max_length=3, default="USD")
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, db_index=True)


class Member(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=12, choices=[(r, r) for r in ("owner", "adult", "member", "viewer")])
    is_active = models.BooleanField(default=True)
    # Where this person lets their messages go: "" (the household's choice), off, local, cloud or account.
    ai_mode = models.CharField(max_length=12, blank=True, default="")
    ai_preview = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["household", "user"], name="household_user_membership")
        ]


class HouseholdInvite(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    created_by = models.ForeignKey(Member, on_delete=models.PROTECT)
    key_hash = models.CharField(max_length=64, unique=True)
    role = models.CharField(max_length=12)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True)
    accepted_at = models.DateTimeField(null=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


class DeviceSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    key_hash = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True)
    channel = models.CharField(max_length=12, default="browser")
    expires_at = models.DateTimeField(null=True)
    session_data = models.JSONField(default=dict)
    auth_hash = models.CharField(max_length=64, blank=True)
    launch_hash = models.CharField(max_length=64, blank=True, db_index=True)


class APIToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    label = models.CharField(max_length=80)
    key_hash = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=16)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    last_used_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Only for an assistant that signed in through the connection screen. Its short access is renewed.
    client_name = models.CharField(max_length=80, blank=True, default="")
    client_hash = models.CharField(max_length=64, blank=True, default="")
    refresh_hash = models.CharField(max_length=64, null=True, unique=True)
    previous_refresh_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    refreshed_at = models.DateTimeField(null=True)
    renew_until = models.DateTimeField(null=True)


class Resource(models.Model):
    """Domain-neutral, indexed documents. No household-specific DDL."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    kind = models.CharField(max_length=16)
    key = models.CharField(max_length=64)
    body = models.JSONField(default=dict)
    owner = models.ForeignKey(Member, on_delete=models.PROTECT)
    archived = models.BooleanField(default=False)
    # The household version that last changed this item. Saves conflict only when it moved on.
    version = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "kind", "key"], name="resource_identity")]
        indexes = [
            models.Index(fields=["household", "kind", "archived"]),
            models.Index(
                models.F("household"),
                KeyTransform("type_key", "body"),
                name="record_type_lookup",
                condition=models.Q(kind="record", archived=False),
            ),
        ]


class ChangeSet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    actor = models.ForeignKey(Member, on_delete=models.PROTECT)
    actor_role = models.CharField(max_length=12, blank=True, default="")
    version = models.PositiveBigIntegerField()
    idempotency_key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    summary = models.CharField(max_length=240)
    source = models.CharField(max_length=12)
    changes = models.JSONField(default=list)
    undo_of = models.ForeignKey("self", null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["household", "idempotency_key"], name="changeset_idempotency"),
            models.UniqueConstraint(fields=["household", "version"], name="changeset_version"),
        ]

    @property
    def personal(self):
        """It only changed how one person sees a page, so nobody else is told."""
        return all(item["kind"] == "view" for item in self.changes)


class Notification(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    recipient = models.ForeignKey(Member, on_delete=models.CASCADE)
    workflow_key = models.CharField(max_length=64)
    record_key = models.CharField(max_length=64)
    occurrence = models.CharField(max_length=100)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["household", "recipient", "workflow_key", "record_key", "occurrence"],
                name="notification_occurrence",
            )
        ]


class LoginThrottle(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    attempts = models.PositiveIntegerField(default=0)
    window_start = models.DateTimeField()
    next_allowed_at = models.DateTimeField(null=True)


class UserPreference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    locale = models.CharField(max_length=12, blank=True)
    theme_scheme = models.CharField(max_length=12, default="inherit")
    last_export_at = models.DateTimeField(null=True)
    passkey_user_handle = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)


class Passkey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    label = models.CharField(max_length=80)
    credential_id = models.BinaryField(unique=True, max_length=1024)
    public_key = models.BinaryField(max_length=4096)
    sign_count = models.PositiveBigIntegerField(default=0)
    rp_id = models.CharField(max_length=253)
    device_type = models.CharField(max_length=32)
    backed_up = models.BooleanField(default=False)
    transports = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)


class PasskeyChallenge(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=12)
    challenge = models.BinaryField(max_length=64)
    session_hash = models.CharField(max_length=64)
    password_proof = models.CharField(max_length=64, blank=True)
    label = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True)


class AgentTurn(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    actor = models.ForeignKey(Member, on_delete=models.CASCADE)
    key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=12, default="running")
    stage = models.CharField(max_length=16, default="planning")
    event_revision = models.PositiveIntegerField(default=0)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "key"], name="turn_idempotency")]


from .assistant_models import (  # noqa: E402,F401
    CloudRequest,
    ConnectionCode,
    HeldDraft,
    ProviderAccount,
)
from .ops_models import WorkerHeartbeat  # noqa: E402,F401
from .telegram_models import (  # noqa: E402,F401
    NotificationDelivery,
    TelegramAccount,
    TelegramChat,
    TelegramChatRoute,
    TelegramLinkToken,
    TelegramMessage,
    TelegramRate,
    TelegramUpdate,
)
