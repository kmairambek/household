"""Private, scanned file objects; record mutations still use the kernel ledger."""

import uuid

from django.db import models


class FileObject(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    actor = models.ForeignKey("household.Member", on_delete=models.PROTECT)
    record_key = models.CharField(max_length=64)
    filename = models.CharField(max_length=120)
    mime_type = models.CharField(max_length=80)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    used = models.BooleanField(default=False)
