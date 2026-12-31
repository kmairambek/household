"""A transactional outbox: an event cannot outlive a rolled-back ChangeSet."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .integration_models import Webhook, WebhookDelivery
from .models import ChangeSet


@receiver(post_save, sender=ChangeSet)
def enqueue_change(sender, instance, created, **kwargs):
    if not created or instance.personal:
        return
    # External events contain metadata only. Private record values and another
    # member's free-text summary never leave through an owner's webhook.
    for hook in Webhook.objects.filter(
        household_id=instance.household_id,
        household__deleted_at__isnull=True,
        enabled=True,
        created_by__is_active=True,
        created_by__user__is_active=True,
        created_by__role="owner",
    ):
        if "changes.committed" not in hook.events:
            continue
        WebhookDelivery.objects.get_or_create(
            household_id=instance.household_id,
            webhook=hook,
            event_key=str(instance.id),
            defaults={
                "event": "changes.committed",
                "payload": {
                    "protocol": "household.v1",
                    "event": "changes.committed",
                    "household_id": str(instance.household_id),
                    "change": {
                        "id": str(instance.id),
                        "version": instance.version,
                        "operation_count": len(instance.changes),
                        "created_at": instance.created_at.isoformat(),
                    },
                },
            },
        )
