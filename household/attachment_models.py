"""Private, scanned file objects; record mutations still use the kernel ledger."""

import uuid

from django.db import models


class FileObject(models.Model):
    """A complete file. It belongs to nothing until a saved change uses it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    actor = models.ForeignKey("household.Member", on_delete=models.PROTECT)
    # Empty for a file that goes into a field: the entry may not exist yet.
    record_key = models.CharField(max_length=64, blank=True)
    filename = models.CharField(max_length=120)
    mime_type = models.CharField(max_length=80)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    # False only when the operator turned the scanner off. The app says so next to the file.
    scanned = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    used = models.BooleanField(default=False)


class FileUpload(models.Model):
    """A file that is still arriving, part by part."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey("household.Household", on_delete=models.CASCADE)
    actor = models.ForeignKey("household.Member", on_delete=models.PROTECT)
    record_key = models.CharField(max_length=64, blank=True)
    filename = models.CharField(max_length=120)
    size = models.PositiveBigIntegerField()
    received = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
