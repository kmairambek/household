"""Telegram identities and short-lived inbox; tenant deliveries use forced RLS."""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class TelegramAccount(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    telegram_id = models.BigIntegerField(unique=True)
    username = models.CharField(max_length=32, blank=True)
    first_name = models.CharField(max_length=64, blank=True)
    language_code = models.CharField(max_length=12, blank=True)
    dm_chat_id = models.BigIntegerField(null=True)
    notifications_enabled = models.BooleanField(default=True)
    active_household = models.ForeignKey("household.Household", null=True, on_delete=models.SET_NULL)
    linked_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True)


class TelegramLinkToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    key_hash = models.CharField(max_length=64, unique=True)
    purpose = models.CharField(max_length=16)
    telegram_id = models.BigIntegerField(null=True)
    household = models.ForeignKey("household.Household", null=True, on_delete=models.CASCADE)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True)
    confirmed_at = models.DateTimeField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    session_hash = models.CharField(max_length=64, blank=True)
    payload_encrypted = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TelegramRate(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    window_start = models.DateTimeField()


class TelegramUpdate(models.Model):
    update_id = models.BigIntegerField(primary_key=True)
    telegram_id = models.BigIntegerField(null=True)
    payload_encrypted = models.TextField(blank=True)
    actor_context = models.JSONField(default=dict)
    status = models.CharField(max_length=12, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now, db_index=True)
    lease = models.UUIDField(null=True)
    last_error = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)


class TelegramMessage(models.Model):
    """Identity-only DM outbox; resource-bearing replies use NotificationDelivery."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    telegram_id = models.BigIntegerField()
    chat_id = models.BigIntegerField()
    event_key = models.CharField(max_length=100, unique=True)
    purpose = models.CharField(max_length=16, default="identity")
    payload_encrypted = models.TextField(blank=True)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=12, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    lease = models.UUIDField(null=True)
    last_error = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TelegramChat(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    chat_id = models.BigIntegerField()
    kind = models.CharField(max_length=12)
    title = models.CharField(max_length=128, blank=True)
    bound_by = models.ForeignKey("household.Member", on_delete=models.PROTECT)
    post_reminders = models.BooleanField(default=True)
    post_activity = models.BooleanField(default=False)
    digest_hour = models.PositiveSmallIntegerField(default=8)
    quiet_start = models.PositiveSmallIntegerField(default=22)
    quiet_end = models.PositiveSmallIntegerField(default=8)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["household", "chat_id"], name="telegram_household_chat"),
            models.UniqueConstraint(
                fields=["chat_id"], condition=models.Q(revoked_at__isnull=True), name="telegram_live_chat"
            ),
        ]


class NotificationDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    notification = models.ForeignKey("household.Notification", null=True, on_delete=models.CASCADE)
    recipient = models.ForeignKey("household.Member", null=True, on_delete=models.CASCADE)
    binding = models.ForeignKey(TelegramChat, null=True, on_delete=models.CASCADE)
    channel = models.CharField(max_length=20)
    chat_id = models.BigIntegerField()
    event_key = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    payload_encrypted = models.TextField(blank=True)
    status = models.CharField(max_length=12, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    response_status = models.PositiveSmallIntegerField(null=True)
    last_error = models.CharField(max_length=80, blank=True)
    lease = models.UUIDField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["channel", "chat_id", "event_key"], name="telegram_delivery_once")
        ]
        indexes = [models.Index(fields=["household", "status", "available_at"])]


class TelegramChatRoute(models.Model):
    """Opaque inbound routing only; chat settings remain in the forced-RLS table."""

    chat_id = models.BigIntegerField(primary_key=True)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
