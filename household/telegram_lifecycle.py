"""Telegram revocation joins the existing account and household lock order."""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import DeviceSession, Household, TelegramAccount, TelegramLinkToken, TelegramMessage


def revoke_telegram(user):
    list(Household.objects.select_for_update().filter(member__user=user).order_by("pk"))
    now = timezone.now()
    DeviceSession.objects.filter(user=user, channel="telegram", revoked_at=None).update(revoked_at=now)
    TelegramLinkToken.objects.filter(user=user).update(used_at=now, payload_encrypted="")
    TelegramMessage.objects.filter(user=user, status__in=["pending", "retry", "sending"]).update(
        status="cancelled", payload_encrypted=""
    )
    TelegramAccount.objects.filter(user=user).delete()


@transaction.atomic
def set_notifications(user, enabled, *, telegram_account_id=None):
    """Dispatch holds a home lock; preference changes follow user→homes too."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    list(Household.objects.select_for_update().filter(member__user=user).order_by("pk"))
    accounts = TelegramAccount.objects.filter(user=user)
    if telegram_account_id is not None:
        accounts = accounts.filter(pk=telegram_account_id)
    return accounts.update(notifications_enabled=enabled)
