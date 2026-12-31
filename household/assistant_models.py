"""What an assistant may hold for one person: proposals, sent requests and connected accounts."""

import uuid

from django.db import models


class HeldDraft(models.Model):
    """Something prepared but not done yet. It belongs to one person and expires."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    member = models.ForeignKey("household.Member", on_delete=models.CASCADE)
    purpose = models.CharField(max_length=20)
    payload = models.JSONField(default=dict)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CloudRequest(models.Model):
    """One request to an outside model: shown before it is sent, and kept as a private receipt."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    member = models.ForeignKey("household.Member", on_delete=models.CASCADE)
    turn = models.ForeignKey("household.AgentTurn", on_delete=models.CASCADE)
    digest = models.CharField(max_length=64)
    host = models.CharField(max_length=200)
    model = models.CharField(max_length=120)
    body_encrypted = models.TextField()
    answer_encrypted = models.TextField(blank=True)
    # waiting: not sent. sent: left the server. answered: the reply arrived. failed: sent, no usable reply.
    status = models.CharField(max_length=12, default="waiting")
    approved = models.BooleanField(default=False)
    sends = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["turn", "digest"], name="cloud_request_once")]
        indexes = [models.Index(fields=["household", "member", "created_at"])]


class ProviderAccount(models.Model):
    """A person's own account at a model provider. Its tokens never leave the server or enter a page."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    member = models.OneToOneField("household.Member", on_delete=models.CASCADE)
    host_id = models.CharField(max_length=80)
    client_id = models.CharField(max_length=200, blank=True)
    pending_encrypted = models.TextField(blank=True)
    tokens_encrypted = models.TextField(blank=True)
    expires_at = models.DateTimeField(null=True)
    models_offered = models.JSONField(default=list)
    model = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ConnectionCode(models.Model):
    """A one-time code that an outside assistant exchanges for its own access."""

    code_hash = models.CharField(primary_key=True, max_length=64)
    member = models.ForeignKey("household.Member", on_delete=models.CASCADE)
    client_hash = models.CharField(max_length=64)
    client_name = models.CharField(max_length=80)
    redirect_uri = models.CharField(max_length=500)
    challenge = models.CharField(max_length=64)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)
    token = models.ForeignKey("household.APIToken", null=True, on_delete=models.CASCADE)
