import json
from datetime import timedelta
from itertools import chain, islice

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Q, Sum
from django.utils import timezone

from crm.inventory.image_cleanup import queue_deletion, safe_key
from crm.inventory.image_models import ImageDeletionJob, ImageUploadReceipt
from crm.inventory.image_operations import write_transaction
from crm.inventory.image_storage import vehicle_image_storage
from crm.inventory.models import Store, VehicleImage


ROOT_PREFIX = "vehicle-images"
KEY_BATCH_SIZE = 100


def storage_entries(storage, path):
    try:
        directories, files = storage.listdir(path)
    except FileNotFoundError:
        return iter(())
    return chain(((item, False) for item in files), ((item, True) for item in directories))


def walk_storage(storage):
    stack = [(ROOT_PREFIX, storage_entries(storage, ROOT_PREFIX))]
    while stack:
        path, entries = stack[-1]
        entry = next(entries, None)
        if entry is None:
            stack.pop()
            continue
        name, directory = entry
        key = f"{path}/{name}"
        if not name or name in {".", ".."} or "/" in name or not safe_key(key):
            yield None
            continue
        yield None if directory else key
        if directory:
            stack.append((key, storage_entries(storage, key)))


def protected_keys(keys):
    protected = set()
    for offset in range(0, len(keys), KEY_BATCH_SIZE):
        batch = keys[offset:offset + KEY_BATCH_SIZE]
        images = VehicleImage.objects.filter(Q(image__in=batch) | Q(thumbnail__in=batch))
        receipts = ImageUploadReceipt.objects.filter(state="pending", lease_until__gt=timezone.now()).filter(
            Q(master_key__in=batch) | Q(thumbnail_key__in=batch)
        )
        protected.update(chain.from_iterable(images.values_list("image", "thumbnail")))
        protected.update(chain.from_iterable(receipts.values_list("master_key", "thumbnail_key")))
    return protected


def already_queued(keys):
    candidates = set(keys)
    jobs = ImageDeletionJob.objects.filter(completed_at__isnull=True, storage_alias="vehicle_images")
    return {key for job_keys in jobs.values_list("keys", flat=True).iterator() for key in job_keys if key in candidates}


def missing_images(storage, limit):
    images = list(VehicleImage.objects.order_by("pk").values_list("pk", "image", "thumbnail")[:limit + 1])
    missing = [
        str(pk) for pk, image, thumbnail in images[:limit]
        if any(not safe_key(key) or not storage.exists(key) for key in (image, thumbnail))
    ]
    return missing, len(images) > limit


def find_orphans(storage, cutoff, limit):
    entries = list(islice(walk_storage(storage), limit + 1))
    keys = [key for key in entries[:limit] if key is not None]
    protected = protected_keys(keys) | already_queued(keys) if keys else set()
    orphans = []
    for key in keys:
        if key in protected:
            continue
        try:
            modified_at = storage.get_modified_time(key)
        except FileNotFoundError:
            continue
        if modified_at < cutoff:
            orphans.append(key)
    return orphans, min(len(entries), limit), len(keys), len(entries) > limit


def enqueue_orphans(orphans):
    def enqueue():
        if not orphans:
            return []
        protected = protected_keys(orphans) | already_queued(orphans)
        remaining = [key for key in orphans if key not in protected]
        jobs = [
            queue_deletion(remaining[offset:offset + KEY_BATCH_SIZE], inline=False)
            for offset in range(0, len(remaining), KEY_BATCH_SIZE)
        ]
        return [str(job.pk) for job in jobs]
    return write_transaction(enqueue)


def logical_image_usage(store_id):
    return VehicleImage.objects.filter(vehicle__store_id=store_id).aggregate(total=Sum("byte_size"))["total"] or 0


def reconcile_quotas(apply, limit):
    result = {"quota_mismatches": 0, "quota_repairs": 0, "quota_conflicts": 0}
    stores = list(Store.objects.order_by("pk").values_list("pk", "image_bytes_used", "image_usage_version")[:limit + 1])
    for store_id, recorded, version in stores[:limit]:
        measured = logical_image_usage(store_id)
        if recorded != measured:
            result["quota_mismatches"] += 1
            if apply:
                changed = write_transaction(
                    lambda: Store.objects.filter(pk=store_id, image_usage_version=version).update(
                        image_bytes_used=measured, image_usage_version=F("image_usage_version") + 1,
                    )
                )
                result["quota_repairs"] += changed
                result["quota_conflicts"] += 1 - changed
    return result, len(stores) > limit


class Command(BaseCommand):
    help = "Relata arquivos de imagem ausentes, objetos órfãos e divergências de cota."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Enfileira órfãos antigos e corrige contadores de cota.")
        parser.add_argument("--limit", type=int, default=10000, help="Limite por varredura de storage, imagens e lojas.")
        parser.add_argument("--grace-hours", type=int, help="Idade mínima de um objeto órfão, em horas.")

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit < 1:
            raise CommandError("--limit deve ser maior que zero.")
        minimum_grace = settings.VEHICLE_IMAGE_RUNTIME["orphan_grace_hours"]
        grace = options["grace_hours"] if options["grace_hours"] is not None else minimum_grace
        if grace < minimum_grace:
            raise CommandError(f"--grace-hours deve ser de pelo menos {minimum_grace} horas.")
        try:
            cutoff = timezone.now() - timedelta(hours=grace)
        except OverflowError as error:
            raise CommandError("--grace-hours excede o intervalo suportado.") from error

        storage = vehicle_image_storage()
        try:
            missing, images_truncated = missing_images(storage, limit)
            orphans, entries, objects, storage_truncated = find_orphans(storage, cutoff, limit)
        except (NotImplementedError, OSError, TypeError, ValueError) as error:
            raise CommandError(
                "Não foi possível inspecionar o storage privado. Verifique suporte a listdir, exists e get_modified_time "
                f"e as permissões do storage ({type(error).__name__})."
            ) from error

        apply = options["apply"]
        jobs = enqueue_orphans(orphans) if apply else []
        quotas, stores_truncated = reconcile_quotas(apply, limit)
        self.stdout.write(json.dumps({
            "mode": "apply" if apply else "report",
            "grace_hours": grace,
            "scan_truncated": images_truncated or storage_truncated or stores_truncated,
            "storage_entries_scanned": entries,
            "storage_objects_scanned": objects,
            "missing_images": len(missing),
            "missing_image_ids": missing,
            "orphan_objects": len(orphans),
            "queued_job_ids": jobs,
            **quotas,
        }))
