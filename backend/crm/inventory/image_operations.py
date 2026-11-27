"""Short database operations shared by gallery, throttling and durable cleanup."""
import logging
import time
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import OperationalError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import APIException

from .image_models import ImageProcessingSlot, ImageRateBucket


logger = logging.getLogger(__name__)


class GalleryError(APIException):
    def __init__(self, message, status=400, code="image_error"):
        self.status_code = status
        super().__init__({"detail": message, "code": code})


def write_transaction(operation):
    """Retry only whole, rolled-back SQLite transactions; never repeat file writes."""
    attempts = settings.VEHICLE_IMAGE_RUNTIME["database_retry_attempts"]
    for attempt in range(attempts):
        try:
            with transaction.atomic():
                return operation()
        except OperationalError as error:
            if "locked" not in str(error).lower() and "busy" not in str(error).lower():
                raise
            if attempt + 1 == attempts:
                raise GalleryError("O banco está ocupado. Atualize a galeria e tente novamente.", 503, "database_busy") from error
            time.sleep(min(0.02 * (attempt + 1), 0.15))


def check_upload_rate(user_id, store_id):
    now = timezone.now()
    window = int(now.timestamp()) // 60

    def consume():
        for scope, limit in [
            (f"user:{user_id}:{window}", settings.VEHICLE_IMAGE_RUNTIME["uploads_per_user_minute"]),
            (f"store:{store_id}:{window}", settings.VEHICLE_IMAGE_RUNTIME["uploads_per_store_minute"]),
        ]:
            ImageRateBucket.objects.get_or_create(scope=scope, defaults={"expires_at": now + timedelta(minutes=2)})
            if not ImageRateBucket.objects.filter(scope=scope, count__lt=limit).update(count=F("count") + 1):
                raise GalleryError("Muitos envios. Aguarde um minuto e tente novamente.", 429, "upload_rate")
    write_transaction(consume)


@contextmanager
def processing_slot():
    """Leases also bound decoder concurrency across Django worker processes."""
    token = uuid4()
    now = timezone.now()
    duration = settings.VEHICLE_IMAGE_RUNTIME["process_timeout_seconds"] + 10

    def acquire():
        for slot_id in range(settings.VEHICLE_IMAGE_RUNTIME["max_concurrent_processing"]):
            ImageProcessingSlot.objects.get_or_create(pk=slot_id, defaults={"lease_until": now})
            if ImageProcessingSlot.objects.filter(pk=slot_id, lease_until__lte=now).update(
                token=token, lease_until=now + timedelta(seconds=duration),
            ):
                return slot_id
        raise GalleryError("O processamento está ocupado. Tente novamente em instantes.", 503, "processing_busy")

    slot_id = write_transaction(acquire)
    try:
        yield
    finally:
        write_transaction(lambda: ImageProcessingSlot.objects.filter(pk=slot_id, token=token).update(
            token=None, lease_until=timezone.now(),
        ))
