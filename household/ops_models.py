"""Operational aggregates only. No tenant resources, credentials or event payloads."""

from django.db import models


class WorkerHeartbeat(models.Model):
    key = models.CharField(max_length=32, primary_key=True, default="worker")
    last_cycle_at = models.DateTimeField()
    last_success_at = models.DateTimeField(null=True)
    cycle_count = models.PositiveBigIntegerField(default=0)
    failure_count = models.PositiveBigIntegerField(default=0)
    reminders_created = models.PositiveBigIntegerField(default=0)
    webhook_delivered = models.PositiveBigIntegerField(default=0)
    telegram_delivered = models.PositiveBigIntegerField(default=0)
    stats = models.JSONField(default=dict)
    stats_at = models.DateTimeField(null=True)
