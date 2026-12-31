"""Outbox rows are committed in the same transaction as their source event."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ChangeSet, Notification
from .telegram_deliveries import enqueue_activity, enqueue_notification


@receiver(post_save, sender=Notification)
def reminder_created(sender, instance, created, **kwargs):
    if created:
        enqueue_notification(instance)


@receiver(post_save, sender=ChangeSet)
def change_created(sender, instance, created, **kwargs):
    if created and not instance.personal:
        enqueue_activity(instance)
