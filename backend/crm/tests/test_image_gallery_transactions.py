from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from threading import Barrier, Event
from uuid import uuid4

import pytest
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from PIL import Image
from rest_framework.exceptions import APIException

from crm.inventory import image_processing, image_services as service
from crm.inventory.image_processing import ProcessedImage
from crm.inventory.image_cleanup import process_pending_deletions
from crm.models import Store, StoreMembership, Vehicle, VehicleImage, ImageUploadReceipt, ImageDeletionJob


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def context(django_user_model, settings, tmp_path, monkeypatch):
    settings.STORAGES = {**settings.STORAGES, "vehicle_images": {
        "BACKEND": "crm.inventory.image_storage.PrivateFileSystemStorage", "OPTIONS": {"location": str(tmp_path)},
    }}
    settings.VEHICLE_IMAGE_RUNTIME = {**settings.VEHICLE_IMAGE_RUNTIME, "cleanup_inline": False}
    user = django_user_model.objects.create_user(username="concurrent-manager")
    store = Store.objects.create(name="Concorrência", slug="concurrency")
    StoreMembership.objects.create(user=user, store=store, role="manager")
    vehicle = Vehicle.objects.create(store=store, brand="Toyota", model="Corolla", year=2022, mileage=0, price="1.00")
    output = BytesIO()
    Image.new("RGB", (32, 24), "blue").save(output, format="JPEG")
    data = output.getvalue()
    processed = ProcessedImage(data, data, 32, 24, 2 * len(data), sha256(data).hexdigest(), sha256(data).hexdigest())
    monkeypatch.setattr(image_processing, "process_vehicle_image", lambda upload: processed)
    storages["vehicle_images"]  # One initialized storage instance, shared by the test threads.
    return user, store, vehicle, processed, tmp_path


def file_for(processed):
    return SimpleUploadedFile("photo.jpg", processed.master, content_type="image/jpeg")


def attempt(operation):
    close_old_connections()
    try:
        return 200, operation()
    except APIException as error:
        return error.status_code, error.detail
    finally:
        close_old_connections()


def seed(vehicle, count):
    images = [VehicleImage.objects.create(vehicle=vehicle, image=f"vehicle-images/seed/{i}.jpg",
                                          thumbnail=f"vehicle-images/seed/t{i}.jpg", position=i,
                                          is_cover=i == 0, width=32, height=24, byte_size=100, sha256="a" * 64)
              for i in range(count)]
    Store.objects.filter(pk=vehicle.store_id).update(image_bytes_used=count * 100)
    return images


def test_real_threads_contend_for_last_gallery_slot(context, monkeypatch):
    user, _, vehicle, processed, _ = context
    seed(vehicle, 29)
    barrier = Barrier(2)
    def simultaneous(upload):
        barrier.wait(timeout=10)
        return processed
    monkeypatch.setattr(image_processing, "process_vehicle_image", simultaneous)
    def send():
        return service.upload_image(user, vehicle.pk, file_for(processed), service.gallery_etag(vehicle.pk, 0), str(uuid4()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(send), range(2)))
    assert sorted(status for status, _ in results) == [200, 412]
    assert vehicle.images.count() == 30
    vehicle.refresh_from_db()
    assert vehicle.images_version == 1


def test_real_threads_contend_for_one_remaining_store_quota(context, monkeypatch):
    user, store, vehicle, processed, _ = context
    other = Vehicle.objects.create(store=store, brand="Ford", model="Ka", year=2020, mileage=0, price="1.00")
    Store.objects.filter(pk=store.pk).update(image_quota_bytes=processed.byte_size)
    barrier = Barrier(2)
    def simultaneous(upload):
        barrier.wait(timeout=10)
        return processed
    monkeypatch.setattr(image_processing, "process_vehicle_image", simultaneous)
    def send(item):
        return attempt(lambda: service.upload_image(user, item.pk, file_for(processed), service.gallery_etag(item.pk, 0), str(uuid4())))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [vehicle, other]))
    assert sorted(status for status, _ in results) == [200, 400]
    store.refresh_from_db()
    assert store.image_bytes_used == processed.byte_size
    assert VehicleImage.objects.count() == 1


@pytest.mark.parametrize("operation", ["cover", "order"])
def test_real_threads_cannot_silently_overwrite_cover_or_order(context, operation):
    user, _, vehicle, _, _ = context
    images = seed(vehicle, 3)
    barrier = Barrier(2)
    def change(index):
        def work():
            barrier.wait(timeout=10)
            header = service.gallery_etag(vehicle.pk, 0)
            if operation == "cover":
                service.set_cover(user, vehicle.pk, images[index + 1].pk, header)
            else:
                ids = [image.pk for image in (list(reversed(images)) if index == 0 else images[1:] + images[:1])]
                service.reorder_images(user, vehicle.pk, ids, header)
        return attempt(work)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, [0, 1]))
    assert sorted(status for status, _ in results) == [200, 412]
    assert vehicle.images.filter(is_cover=True).count() == 1
    assert list(vehicle.images.values_list("position", flat=True)) == [0, 1, 2]


def test_concurrent_same_key_returns_pending_then_replays_without_duplicate(context, monkeypatch):
    user, _, vehicle, processed, _ = context
    started, release = Event(), Event()
    def paused(upload):
        started.set()
        assert release.wait(10)
        return processed
    monkeypatch.setattr(image_processing, "process_vehicle_image", paused)
    key = str(uuid4())
    def send():
        return service.upload_image(user, vehicle.pk, file_for(processed), service.gallery_etag(vehicle.pk, 0), key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt, send)
        try:
            assert started.wait(10)
            second = pool.submit(attempt, send).result(timeout=10)
            assert second[0] == 409
        finally:
            release.set()
        assert first.result(timeout=10)[0] == 200
    replay = send()
    assert replay[1] is True
    assert VehicleImage.objects.count() == 1


@pytest.mark.parametrize("interruption,status", [("delete", 404), ("revoke", 403)])
def test_vehicle_delete_or_permission_revocation_during_processing(context, monkeypatch, interruption, status):
    user, store, vehicle, processed, directory = context
    started, release = Event(), Event()
    def paused(upload):
        started.set()
        assert release.wait(10)
        return processed
    monkeypatch.setattr(image_processing, "process_vehicle_image", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(attempt, lambda: service.upload_image(user, vehicle.pk, file_for(processed),
                                                                  service.gallery_etag(vehicle.pk, 0), str(uuid4())))
        try:
            assert started.wait(10)
            if interruption == "delete":
                Vehicle.objects.filter(pk=vehicle.pk).delete()
            else:
                StoreMembership.objects.filter(user=user, store=store).update(role="seller")
        finally:
            release.set()
        assert future.result(timeout=10)[0] == status
    assert not VehicleImage.objects.exists()
    store.refresh_from_db()
    assert store.image_bytes_used == 0
    process_pending_deletions(force=True)
    assert list(directory.rglob("*.jpg")) == []


def test_second_variant_storage_failure_is_recoverable(context, monkeypatch):
    user, store, vehicle, processed, directory = context
    storage = storages["vehicle_images"]
    original = storage.save
    writes = 0
    def fail_second(name, content, *args, **kwargs):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("simulated private provider failure")
        return original(name, content, *args, **kwargs)
    monkeypatch.setattr(storage, "save", fail_second)
    status, _ = attempt(lambda: service.upload_image(user, vehicle.pk, file_for(processed),
                                                   service.gallery_etag(vehicle.pk, 0), str(uuid4())))
    assert status == 503
    assert not VehicleImage.objects.exists()
    assert ImageDeletionJob.objects.filter(completed_at__isnull=True).exists()
    assert ImageUploadReceipt.objects.get().state == "failed"
    store.refresh_from_db()
    assert store.image_bytes_used == 0
    process_pending_deletions(force=True)
    assert list(directory.rglob("*.jpg")) == []


def test_storage_delete_failure_remains_pending_and_can_be_retried(context, monkeypatch):
    user, store, vehicle, processed, directory = context
    image_id, _ = service.upload_image(user, vehicle.pk, file_for(processed), service.gallery_etag(vehicle.pk, 0), str(uuid4()))
    service.delete_image(user, vehicle.pk, image_id, service.gallery_etag(vehicle.pk, 1))
    storage = storages["vehicle_images"]
    original = storage.delete
    def unavailable(key):
        raise OSError("simulated unavailable storage")
    monkeypatch.setattr(storage, "delete", unavailable)
    result = process_pending_deletions(force=True)
    assert result["completed"] == 0 and result["remaining"] == 1
    job = ImageDeletionJob.objects.get()
    assert job.attempts == 1 and job.last_error and job.completed_at is None
    assert not VehicleImage.objects.exists()
    store.refresh_from_db()
    assert store.image_bytes_used == 0
    monkeypatch.setattr(storage, "delete", original)
    assert process_pending_deletions(force=True)["remaining"] == 0
    assert process_pending_deletions(force=True)["examined"] == 0
    assert list(directory.rglob("*.jpg")) == []


def test_deletion_outbox_rolls_back_with_metadata_and_quota(context):
    user, store, vehicle, processed, _ = context
    image_id, _ = service.upload_image(user, vehicle.pk, file_for(processed), service.gallery_etag(vehicle.pk, 0), str(uuid4()))
    with pytest.raises(ValueError), transaction.atomic():
        VehicleImage.objects.get(pk=image_id).delete()
        raise ValueError("rollback")
    assert VehicleImage.objects.filter(pk=image_id).exists()
    assert not ImageDeletionJob.objects.exists()
    store.refresh_from_db()
    vehicle.refresh_from_db()
    assert store.image_bytes_used == processed.byte_size and vehicle.images_version == 1


def test_sqlite_exclusive_contention_returns_controlled_unavailable(context, settings):
    user, _, vehicle, _, _ = context
    image = seed(vehicle, 1)[0]
    settings.VEHICLE_IMAGE_RUNTIME = {**settings.VEHICLE_IMAGE_RUNTIME, "database_retry_attempts": 2}
    ready, proceed = Event(), Event()
    def work():
        close_old_connections()
        connection.ensure_connection()
        ready.set()
        assert proceed.wait(10)
        return attempt(lambda: service.set_cover(user, vehicle.pk, image.pk, service.gallery_etag(vehicle.pk, 0)))
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(work)
        assert ready.wait(10)
        connection.cursor().execute("BEGIN EXCLUSIVE")
        try:
            proceed.set()
            assert result.result(timeout=10)[0] == 503
        finally:
            connection.commit()
