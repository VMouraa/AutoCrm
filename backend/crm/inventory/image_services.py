"""Authorized gallery operations with compare-and-swap revisions and durable journals."""
import hashlib
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from .image_cleanup import queue_deletion
from .image_models import ImageUploadReceipt
from .image_operations import GalleryError, check_upload_rate, processing_slot, write_transaction
from .image_storage import vehicle_image_key, vehicle_image_storage, vehicle_thumbnail_key
from .models import Store, StoreMembership, Vehicle, VehicleImage


logger = logging.getLogger(__name__)


def authorized_vehicle(user, vehicle_id, *, write=False):
    return write_transaction(lambda: _authorized_vehicle(user, vehicle_id, write=write))


def _authorized_vehicle(user, vehicle_id, *, write=False):
    vehicle = (Vehicle.objects.filter(store__memberships__user=user,
                                     store__memberships__user__is_active=True)
               .select_related("store").distinct().filter(pk=vehicle_id).first())
    if vehicle is None:
        raise NotFound("Veículo não encontrado.")
    if write and not StoreMembership.objects.filter(user=user, store_id=vehicle.store_id, role="manager").exists():
        raise PermissionDenied("Somente gerentes desta loja podem gerenciar as imagens.")
    return vehicle


def gallery_etag(vehicle_id, revision):
    return f'"vehicle-{vehicle_id}-images-{revision}"'


def expected_revision(header, vehicle_id):
    if not header:
        raise GalleryError("Atualize a galeria antes de salvar.", 428, "revision_required")
    match = re.fullmatch(r'"vehicle-(\d+)-images-(\d+)"', header)
    if not match or int(match[1]) != vehicle_id:
        raise GalleryError("A revisão da galeria é inválida.", 412, "stale_revision")
    return int(match[2])


def image_data(image):
    content = reverse("vehicle-image-content", args=[image.vehicle_id, image.pk])
    return {
        "id": str(image.pk), "vehicle": image.vehicle_id, "is_cover": image.is_cover,
        "position": image.position, "width": image.width, "height": image.height,
        "byte_size": image.byte_size, "content_type": image.content_type,
        "sha256": image.sha256, "created_at": image.created_at.isoformat(),
        "master_url": f"{content}?variant=master", "thumbnail_url": f"{content}?variant=thumbnail",
    }


def gallery_data(user, vehicle_id):
    return write_transaction(lambda: _gallery_data(user, vehicle_id))


def _gallery_data(user, vehicle_id):
    vehicle = authorized_vehicle(user, vehicle_id)
    images = list(vehicle.images.all())
    policy = settings.VEHICLE_IMAGE_POLICY
    return {
        "vehicle": vehicle.pk, "revision": vehicle.images_version,
        "count": len(images), "images": [image_data(image) for image in images],
        "can_manage": StoreMembership.objects.filter(user=user, store_id=vehicle.store_id, role="manager").exists(),
        "limits": {"max_images": policy["max_images_per_vehicle"], "max_upload_bytes": policy["max_upload_bytes"],
                   "input_formats": list(policy["input_formats"])},
        "usage": {"used_bytes": vehicle.store.image_bytes_used,
                  "quota_bytes": effective_quota(vehicle.store)},
    }


def effective_quota(store):
    return store.image_quota_bytes if store.image_quota_bytes is not None else settings.VEHICLE_IMAGE_POLICY["store_quota_bytes"]


def claim_revision(user, vehicle, revision, *, increment=True):
    changed = Vehicle.objects.filter(
        pk=vehicle.pk, store_id=vehicle.store_id, images_version=revision,
        store__memberships__user=user, store__memberships__role="manager",
        store__memberships__user__is_active=True,
    ).update(images_version=F("images_version") + (1 if increment else 0))
    if not changed:
        authorized_vehicle(user, vehicle.pk, write=True)
        raise GalleryError("A galeria foi alterada. Atualize e confirme sua ação novamente.", 412, "stale_revision")


def normalize_gallery(vehicle_id):
    """Use a disjoint temporary range to honor SQLite's immediate uniqueness."""
    remaining = list(VehicleImage.objects.filter(vehicle_id=vehicle_id).order_by("position", "pk"))
    if not remaining:
        return
    offset = max(image.position for image in remaining) + len(remaining) + 1
    VehicleImage.objects.filter(vehicle_id=vehicle_id).update(position=F("position") + offset)
    for index, image in enumerate(remaining):
        VehicleImage.objects.filter(pk=image.pk).update(position=index)
    if not any(image.is_cover for image in remaining):
        VehicleImage.objects.filter(pk=remaining[0].pk).update(is_cover=True)


def _receipt_result(receipt, digest):
    if receipt.input_sha256 != digest:
        raise GalleryError("Esta tentativa já foi usada com outro arquivo. Selecione uma nova tentativa.", 409, "idempotency_mismatch")
    if receipt.state == "deleted":
        raise GalleryError("A imagem desta tentativa já foi excluída; ela não será recriada.", 410, "upload_deleted")
    if receipt.state == "complete":
        if not VehicleImage.objects.filter(pk=receipt.image_id, vehicle_id=receipt.vehicle_reference).exists():
            raise GalleryError("A imagem desta tentativa já foi excluída.", 410, "upload_deleted")
        return True
    return False


def _claim_upload(user, vehicle, key_digest, digest):
    now = timezone.now()

    def claim():
        defaults = {"vehicle": vehicle, "input_sha256": digest,
                    "lease_until": now + timedelta(seconds=settings.VEHICLE_IMAGE_RUNTIME["upload_lease_seconds"]),
                    "expires_at": now + timedelta(hours=settings.VEHICLE_IMAGE_RUNTIME["idempotency_hours"])}
        receipt, created = ImageUploadReceipt.objects.get_or_create(
            user=user, vehicle_reference=vehicle.pk, key_digest=key_digest, defaults=defaults)
        if not created:
            if _receipt_result(receipt, digest):
                return receipt, True
            if receipt.state == "pending" and receipt.lease_until > now:
                raise GalleryError("Esta imagem ainda está sendo processada. Consulte a galeria antes de repetir.", 409, "upload_pending")
            queue_deletion([receipt.master_key, receipt.thumbnail_key])
            receipt.state = "pending"
            receipt.lease_until = defaults["lease_until"]
        candidate = VehicleImage(id=receipt.image_id)
        receipt.master_key = vehicle_image_key(candidate, "")
        receipt.thumbnail_key = vehicle_thumbnail_key(candidate, "")
        receipt.save(update_fields=["master_key", "thumbnail_key", "state", "lease_until"])
        return receipt, False
    return write_transaction(claim)


def upload_image(user, vehicle_id, upload, if_match, idempotency_key):
    from .image_processing import hash_vehicle_upload, process_vehicle_image, ImageProcessingError

    vehicle = authorized_vehicle(user, vehicle_id, write=True)
    if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", idempotency_key):
        raise ValidationError({"detail": "Informe uma chave de idempotência válida para o arquivo."})
    try:
        digest = hash_vehicle_upload(upload)
    except ImageProcessingError as error:
        raise ValidationError({"image": [str(error)]}) from error
    key_digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
    existing = ImageUploadReceipt.objects.filter(user=user, vehicle_reference=vehicle.pk, key_digest=key_digest).first()
    if existing and existing.expires_at <= timezone.now() and existing.state != "pending":
        write_transaction(lambda: ImageUploadReceipt.objects.filter(pk=existing.pk).delete())
        existing = None
    if existing and _receipt_result(existing, digest):
        return existing.image_id, True  # Legitimate replay precedes the stale If-Match check.
    revision = expected_revision(if_match, vehicle_id)
    if vehicle.images_version != revision:
        raise GalleryError("A galeria foi alterada. Atualize antes de enviar.", 412, "stale_revision")
    check_upload_rate(user.pk, vehicle.store_id)
    if vehicle.images.count() >= settings.VEHICLE_IMAGE_POLICY["max_images_per_vehicle"]:
        raise ValidationError({"image": ["O veículo já atingiu o limite de imagens."]})
    receipt, replay = _claim_upload(user, vehicle, key_digest, digest)
    if replay:
        return receipt.image_id, True
    try:
        with processing_slot():
            processed = process_vehicle_image(upload)
        authorized_vehicle(user, vehicle.pk, write=True)
        storage = vehicle_image_storage()
        actual_master = storage.save(receipt.master_key, ContentFile(processed.master))
        write_transaction(lambda: ImageUploadReceipt.objects.filter(pk=receipt.pk).update(master_key=actual_master))
        receipt.master_key = actual_master
        actual_thumb = storage.save(receipt.thumbnail_key, ContentFile(processed.thumbnail))
        write_transaction(lambda: ImageUploadReceipt.objects.filter(pk=receipt.pk).update(thumbnail_key=actual_thumb))
        receipt.thumbnail_key = actual_thumb

        def commit():
            claim_revision(user, vehicle, revision)
            current_receipt = ImageUploadReceipt.objects.get(pk=receipt.pk)
            if current_receipt.state != "pending" or current_receipt.lease_until <= timezone.now():
                raise GalleryError("A tentativa expirou. Consulte a galeria antes de repetir.", 409, "upload_expired")
            count = VehicleImage.objects.filter(vehicle=vehicle).count()
            if count >= settings.VEHICLE_IMAGE_POLICY["max_images_per_vehicle"]:
                raise ValidationError({"image": ["O veículo já atingiu o limite de imagens."]})
            store = Store.objects.get(pk=vehicle.store_id)
            quota = effective_quota(store)
            if not Store.objects.filter(pk=store.pk, image_bytes_used__lte=quota - processed.byte_size).update(
                image_bytes_used=F("image_bytes_used") + processed.byte_size,
                image_usage_version=F("image_usage_version") + 1,
            ):
                raise ValidationError({"image": ["A loja atingiu sua cota de armazenamento de imagens."]})
            image = VehicleImage(id=receipt.image_id, vehicle_id=vehicle.pk,
                                 image=receipt.master_key, thumbnail=receipt.thumbnail_key,
                                 position=count, is_cover=count == 0, width=processed.width,
                                 height=processed.height, byte_size=processed.byte_size,
                                 content_type="image/jpeg", sha256=processed.sha256)
            image.full_clean()
            image.save(force_insert=True)
            ImageUploadReceipt.objects.filter(pk=receipt.pk).update(state="complete")
            return image.pk
        image_id = write_transaction(commit)
        logger.info("vehicle_image_uploaded", extra={"vehicle_id": vehicle.pk, "image_id": str(image_id), "user_id": user.pk})
        return image_id, False
    except Exception as error:
        def compensate():
            current = ImageUploadReceipt.objects.get(pk=receipt.pk)
            if current.state not in {"complete", "deleted"}:
                current.state = "failed"
                current.save(update_fields=["state"])
                queue_deletion([current.master_key, current.thumbnail_key])
        write_transaction(compensate)
        if isinstance(error, ImageProcessingError):
            if type(error).__name__ in {"ProcessingBusyError", "ImageProcessingUnavailableError"}:
                raise GalleryError(str(error), 503, "processing_unavailable") from error
            raise ValidationError({"image": [str(error)]}) from error
        if isinstance(error, (OSError, IntegrityError)):
            logger.warning("vehicle_image_storage_failed", extra={"receipt_id": str(receipt.pk), "error_type": type(error).__name__})
            raise GalleryError("Não foi possível armazenar a imagem. Consulte a galeria e tente novamente.", 503, "storage_unavailable") from error
        raise


def set_cover(user, vehicle_id, image_id, if_match):
    vehicle = authorized_vehicle(user, vehicle_id, write=True)
    revision = expected_revision(if_match, vehicle_id)

    def change():
        claim_revision(user, vehicle, revision)
        if not VehicleImage.objects.filter(pk=image_id, vehicle=vehicle).exists():
            raise NotFound("Imagem não encontrada.")
        VehicleImage.objects.filter(vehicle=vehicle, is_cover=True).update(is_cover=False)
        VehicleImage.objects.filter(pk=image_id, vehicle=vehicle).update(is_cover=True)
    write_transaction(change)


def reorder_images(user, vehicle_id, image_ids, if_match):
    vehicle = authorized_vehicle(user, vehicle_id, write=True)
    revision = expected_revision(if_match, vehicle_id)

    def reorder():
        claim_revision(user, vehicle, revision)
        existing = set(VehicleImage.objects.filter(vehicle=vehicle).values_list("pk", flat=True))
        if len(set(image_ids)) != len(image_ids) or set(image_ids) != existing:
            raise ValidationError({"image_ids": ["Informe todas as imagens deste veículo, uma única vez."]})
        if not image_ids:
            return
        maximum = max(VehicleImage.objects.filter(vehicle=vehicle).values_list("position", flat=True))
        VehicleImage.objects.filter(vehicle=vehicle).update(position=F("position") + maximum + len(image_ids) + 1)
        for position, image_id in enumerate(image_ids):
            VehicleImage.objects.filter(pk=image_id, vehicle=vehicle).update(position=position)
    write_transaction(reorder)


def delete_image(user, vehicle_id, image_id, if_match):
    vehicle = authorized_vehicle(user, vehicle_id, write=True)
    revision = expected_revision(if_match, vehicle_id)

    def remove():
        # The post_delete signal increments revision and repairs cover/order.
        claim_revision(user, vehicle, revision, increment=False)
        image = VehicleImage.objects.filter(pk=image_id, vehicle=vehicle).first()
        if image is None:
            raise NotFound("Imagem não encontrada.")
        image.delete()
    write_transaction(remove)
