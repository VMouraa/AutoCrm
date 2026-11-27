"""Durable operational state for private gallery writes and file recovery."""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import Vehicle


class ImageUploadReceipt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vehicle = models.ForeignKey(Vehicle, null=True, on_delete=models.SET_NULL)
    vehicle_reference = models.PositiveBigIntegerField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    key_digest = models.CharField(max_length=64)
    input_sha256 = models.CharField(max_length=64)
    image_id = models.UUIDField(default=uuid4)
    state = models.CharField(max_length=10, default="pending", choices=[
        ("pending", "Pendente"), ("complete", "Concluído"), ("deleted", "Excluído"), ("failed", "Falhou"),
    ])
    master_key = models.CharField(max_length=255, blank=True)
    thumbnail_key = models.CharField(max_length=255, blank=True)
    lease_until = models.DateTimeField()
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "vehicle_reference", "key_digest"],
                                              name="unique_image_upload_attempt")]
        indexes = [models.Index(fields=["state", "lease_until"], name="image_upload_lease_idx")]


class ImageDeletionJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    storage_alias = models.CharField(max_length=40, default="vehicle_images")
    keys = models.JSONField()
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=240, blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    locked_until = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["completed_at", "next_attempt_at"], name="image_cleanup_due_idx")]


class ImageRateBucket(models.Model):
    scope = models.CharField(max_length=120, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()


class ImageProcessingSlot(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True)
    token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(default=timezone.now)
