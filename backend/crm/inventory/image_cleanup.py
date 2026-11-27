"""Durable deletion outbox. Database commits never depend on storage availability."""
import logging
from datetime import timedelta
from pathlib import PurePosixPath

from django.conf import settings
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .image_models import ImageDeletionJob, ImageUploadReceipt, ImageRateBucket
from .image_operations import write_transaction
from .models import VehicleImage


logger = logging.getLogger(__name__)


def queue_deletion(keys, *, inline=True):
    keys = list(dict.fromkeys(str(key) for key in keys if key))
    if not keys:
        return None
    job = ImageDeletionJob.objects.create(keys=keys)
    if inline and settings.VEHICLE_IMAGE_RUNTIME["cleanup_inline"]:
        transaction.on_commit(lambda: process_deletion_job(job.pk), robust=True)
    return job


def safe_key(key):
    path = PurePosixPath(key)
    return bool(key) and not path.is_absolute() and ".." not in path.parts and "\\" not in key and ":" not in key and "\0" not in key


def process_deletion_job(job_id, *, force=False):
    now = timezone.now()
    eligible = ImageDeletionJob.objects.filter(pk=job_id, completed_at__isnull=True).filter(
        Q(locked_until__isnull=True) | Q(locked_until__lte=now))
    if not force:
        eligible = eligible.filter(next_attempt_at__lte=now)
    claimed = write_transaction(lambda: eligible.update(locked_until=now + timedelta(seconds=60), attempts=F("attempts") + 1))
    if not claimed:
        return False
    job = ImageDeletionJob.objects.get(pk=job_id)
    try:
        if job.storage_alias != "vehicle_images":
            raise ValueError("Invalid storage alias")
        storage = storages[job.storage_alias]
        for key in job.keys:
            if not safe_key(key):
                raise ValueError("Invalid object key")
            if VehicleImage.objects.filter(Q(image=key) | Q(thumbnail=key)).exists():
                raise ValueError("Object is still referenced")
            if ImageUploadReceipt.objects.filter(state="pending", lease_until__gt=timezone.now()).filter(
                Q(master_key=key) | Q(thumbnail_key=key)
            ).exists():
                raise ValueError("Object belongs to an active upload")
            if storage.exists(key):
                storage.delete(key)
        write_transaction(lambda: ImageDeletionJob.objects.filter(pk=job.pk).update(
            completed_at=timezone.now(), locked_until=None, last_error=""))
        return True
    except Exception as error:
        # Keep retry state; never log file contents, input names or provider credentials.
        logger.warning("image_cleanup_failed", extra={"job_id": str(job.pk), "error_type": type(error).__name__})
        write_transaction(lambda: ImageDeletionJob.objects.filter(pk=job.pk).update(
            locked_until=None, last_error=f"{type(error).__name__}: falha ao remover arquivo privado",
            next_attempt_at=timezone.now() + timedelta(seconds=min(3600, 2 ** min(job.attempts, 10)))))
        return False


def process_pending_deletions(limit=100, *, force=False):
    query = ImageDeletionJob.objects.filter(completed_at__isnull=True).filter(
        Q(locked_until__isnull=True) | Q(locked_until__lte=timezone.now())
    ).order_by("created_at")
    if not force:
        query = query.filter(next_attempt_at__lte=timezone.now())
    ids = list(query.values_list("pk", flat=True)[:limit])
    completed = sum(process_deletion_job(pk, force=force) for pk in ids)
    return {"examined": len(ids), "completed": completed, "remaining": ImageDeletionJob.objects.filter(completed_at__isnull=True).count()}


def recover_expired_uploads(*, inline=True):
    now = timezone.now()
    ids = list(ImageUploadReceipt.objects.filter(state="pending", lease_until__lte=now).values_list("pk", flat=True))
    recovered = 0
    for pk in ids:
        def recover():
            if ImageUploadReceipt.objects.filter(pk=pk, state="pending", lease_until__lte=now).update(state="failed"):
                receipt = ImageUploadReceipt.objects.get(pk=pk)
                queue_deletion([receipt.master_key, receipt.thumbnail_key], inline=inline)
                return 1
            return 0
        recovered += write_transaction(recover)
    ImageUploadReceipt.objects.filter(expires_at__lte=now).exclude(state="pending").delete()
    ImageRateBucket.objects.filter(expires_at__lte=now).delete()
    ImageDeletionJob.objects.filter(completed_at__lt=now - timedelta(days=7)).delete()
    return recovered
