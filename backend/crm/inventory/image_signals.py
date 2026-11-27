"""Keep deletion, quota release and the durable file outbox in one transaction."""
from django.db.models import Case, F, PositiveBigIntegerField, Value, When
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from .image_cleanup import queue_deletion
from .image_models import ImageUploadReceipt
from .models import Store, Vehicle, VehicleImage


@receiver(pre_delete, sender=VehicleImage, dispatch_uid="crm.lock_vehicle_image_delete")
def lock_vehicle_image_delete(sender, instance, using, **kwargs):
    # A real UPDATE serializes with gallery writes on SQLite and row-locking DBs.
    Vehicle.objects.using(using).filter(pk=instance.vehicle_id).update(images_version=F("images_version"))
    instance._image_store_id = Vehicle.objects.using(using).filter(pk=instance.vehicle_id).values_list("store_id", flat=True).first()


@receiver(post_delete, sender=VehicleImage, dispatch_uid="crm.queue_vehicle_image_cleanup")
def queue_vehicle_image_cleanup(sender, instance, using, **kwargs):
    from .image_services import normalize_gallery

    queue_deletion([str(instance.image), str(instance.thumbnail)])
    ImageUploadReceipt.objects.using(using).filter(image_id=instance.pk).update(state="deleted")
    store_id = getattr(instance, "_image_store_id", None)
    if store_id is not None:
        Store.objects.using(using).filter(pk=store_id).update(
            image_bytes_used=Case(When(image_bytes_used__gte=instance.byte_size,
                                      then=F("image_bytes_used") - instance.byte_size),
                                  default=Value(0), output_field=PositiveBigIntegerField()),
            image_usage_version=F("image_usage_version") + 1,
        )
    Vehicle.objects.using(using).filter(pk=instance.vehicle_id).update(images_version=F("images_version") + 1)
    normalize_gallery(instance.vehicle_id)
