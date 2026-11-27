import re
from importlib import import_module
from uuid import UUID

import pytest
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import Storage, storages
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import override_settings
from django.urls import resolve, Resolver404
from rest_framework.test import APIClient

from crm.models import Store, StoreMembership, Vehicle


pytestmark = pytest.mark.django_db


@pytest.fixture
def image_model():
    model = apps.all_models["crm"].get("vehicleimage")
    assert model is not None, "VehicleImage deve ser descoberto no app crm."
    return model


@pytest.fixture
def vehicle():
    store = Store.objects.create(name="Loja de imagens", slug="image-store")
    return Vehicle.objects.create(store=store, brand="Toyota", model="Corolla", year=2022,
                                  mileage=100, price="100000.00")


@pytest.fixture
def image_factory(image_model, vehicle):
    def create(**overrides):
        values = dict(vehicle=vehicle, image="vehicle-images/test/master.jpg",
                      thumbnail="vehicle-images/test/thumbnail.jpg", position=0,
                      width=1600, height=900, byte_size=10000,
                      content_type="image/jpeg", sha256="a" * 64)
        values.update(overrides)
        return image_model.objects.create(**values)
    return create


def test_model_discovery_relationship_and_initial_revision(vehicle):
    image_model = apps.all_models["crm"].get("vehicleimage")
    assert image_model is not None, "VehicleImage deve ser descoberto no app crm."
    image = image_model.objects.create(vehicle=vehicle, image="vehicle-images/test/master.jpg",
                                       thumbnail="vehicle-images/test/thumbnail.jpg", position=0,
                                       width=1600, height=900, byte_size=10000,
                                       content_type="image/jpeg", sha256="a" * 64)
    assert isinstance(image.id, UUID)
    assert image.vehicle == vehicle
    assert list(vehicle.images.all()) == [image]
    assert not any(field.name == "store" for field in image_model._meta.fields)
    assert image.created_at is not None
    assert image.is_cover is False
    assert vehicle.images_version == 0
    assert not Vehicle._meta.get_field("images_version").editable
    assert import_module("crm.models").VehicleImage is image_model


def test_at_most_one_cover_per_vehicle(image_factory, vehicle):
    image_factory(is_cover=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        image_factory(is_cover=True, position=1)
    # Non-cover images and a cover belonging to a different vehicle remain valid.
    image_factory(position=1)
    other = Vehicle.objects.create(store=vehicle.store, brand="Ford", model="Ka", year=2020,
                                   mileage=0, price="1.00")
    image_factory(vehicle=other, is_cover=True)
    assert vehicle.images.count() == 2


def test_positions_are_unique_within_each_vehicle(image_factory, vehicle):
    image_factory(position=3)
    with pytest.raises(IntegrityError), transaction.atomic():
        image_factory(position=3)
    image_factory(position=0)
    assert list(vehicle.images.values_list("position", flat=True)) == [0, 3]


def test_same_position_is_allowed_in_other_vehicle(image_factory, vehicle):
    image_factory(position=3)
    other = Vehicle.objects.create(store=vehicle.store, brand="Ford", model="Ka", year=2020,
                                   mileage=0, price="1.00")
    image_factory(vehicle=other, position=3)
    assert other.images.get().position == 3


@pytest.mark.parametrize("field,value", [
    ("position", -1), ("width", 0), ("width", -1), ("height", 0),
    ("height", -1), ("byte_size", 0), ("byte_size", -1),
])
def test_database_rejects_invalid_metrics(image_factory, field, value):
    with pytest.raises(IntegrityError), transaction.atomic():
        image_factory(**{field: value})


def test_database_rejects_non_jpeg_metadata(image_factory):
    with pytest.raises(IntegrityError), transaction.atomic():
        image_factory(content_type="image/png")


@pytest.mark.parametrize("field", ["image", "thumbnail", "sha256"])
def test_database_rejects_incomplete_image_record(image_factory, field):
    with pytest.raises(IntegrityError), transaction.atomic():
        image_factory(**{field: ""})


@pytest.mark.parametrize("field", ["image", "thumbnail", "sha256"])
def test_model_validation_rejects_incomplete_image_record(image_factory, field):
    image = image_factory()
    setattr(image, field, "")
    with pytest.raises(ValidationError):
        image.full_clean()


def test_gallery_revision_cannot_be_negative(vehicle):
    with pytest.raises(IntegrityError), transaction.atomic():
        Vehicle.objects.filter(pk=vehicle.pk).update(images_version=-1)


@pytest.mark.parametrize("field,value", [
    ("width", 0), ("height", 0), ("byte_size", 0), ("position", -1),
    ("sha256", "invalid"), ("sha256", "A" * 64), ("content_type", "image/png"),
])
def test_model_validation_rejects_invalid_metadata(image_factory, field, value):
    image = image_factory()
    setattr(image, field, value)
    with pytest.raises(ValidationError) as cause:
        image.full_clean()
    assert field in cause.value.message_dict


def test_positive_metadata_validates_and_cover_is_not_automatically_assigned(image_factory):
    image = image_factory()
    image.full_clean()
    assert not image.is_cover  # Exactly one cover is a future gallery service invariant.


@pytest.mark.parametrize("delete_target", ["image", "image_queryset", "vehicle", "vehicle_queryset"])
def test_deletion_with_images_is_safely_unavailable(image_factory, vehicle, delete_target):
    image = image_factory()
    targets = {"image": image, "image_queryset": type(image).objects.filter(pk=image.pk),
               "vehicle": vehicle, "vehicle_queryset": Vehicle.objects.filter(pk=vehicle.pk)}
    with pytest.raises(ProtectedError), transaction.atomic():
        targets[delete_target].delete()
    assert Vehicle.objects.filter(pk=vehicle.pk).exists()
    assert type(image).objects.filter(pk=image.pk).exists()


def test_vehicle_without_images_can_still_be_deleted(vehicle):
    vehicle.delete()
    assert not Vehicle.objects.exists()


def test_existing_vehicle_api_keeps_contract_and_rejects_unsafe_delete(image_factory, vehicle, django_user_model):
    user = django_user_model.objects.create_user(username="image-manager")
    StoreMembership.objects.create(store=vehicle.store, user=user, role="manager")
    api = APIClient(enforce_csrf_checks=True)
    api.force_login(user)
    csrf = api.get("/api/auth/session/").json()["csrfToken"]
    url = f"/api/vehicles/{vehicle.pk}/"
    original_fields = set(api.get(url).json())
    image_factory()
    assert set(api.get(url).json()) == original_fields
    response = api.patch(url, {"status": "reserved", "images_version": 999},
                         format="json", HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 200
    vehicle.refresh_from_db()
    assert vehicle.status == "reserved" and vehicle.images_version == 0
    response = api.delete(url, HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 400
    assert "imagens" in response.json()["detail"]
    assert Vehicle.objects.filter(pk=vehicle.pk).exists()


def test_image_policy_defaults_are_centralized():
    assert hasattr(settings, "VEHICLE_IMAGE_POLICY"), "Falta a política central de imagens."
    policy = settings.VEHICLE_IMAGE_POLICY
    assert policy == {
        "max_images_per_vehicle": 30, "max_upload_bytes": 20 * 1024**2,
        "max_pixels": 50_000_000, "max_input_side": 8192,
        "input_formats": ("JPEG", "PNG", "WEBP"), "max_webp_frames": 1, "output_format": "JPEG",
        "max_output_side": 2560, "jpeg_quality": 85,
        "max_thumbnail_side": 480, "store_quota_bytes": 5 * 1024**3,
    }


def test_policy_can_be_overridden_without_changing_model_schema(settings):
    assert hasattr(settings, "VEHICLE_IMAGE_POLICY")
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, "max_images_per_vehicle": 10}
    assert settings.VEHICLE_IMAGE_POLICY["max_images_per_vehicle"] == 10


def test_private_storage_saves_without_exposing_urls(tmp_path):
    assert "vehicle_images" in settings.STORAGES
    config = {**settings.STORAGES, "vehicle_images": {
        "BACKEND": "crm.inventory.image_storage.PrivateFileSystemStorage",
        "OPTIONS": {"location": str(tmp_path)},
    }}
    with override_settings(STORAGES=config):
        storage = import_module("crm.inventory.image_storage").vehicle_image_storage()
        assert isinstance(storage, Storage)
        key = storage.save("vehicle-images/test/probe.jpg", ContentFile(b"storage test only"))
        with storage.open(key, "rb") as stream:
            assert stream.read() == b"storage test only"
        with pytest.raises(ValueError, match="privad"):
            storage.url(key)
        assert storage is storages["vehicle_images"]
        assert storage.file_permissions_mode == 0o600
        assert storage.directory_permissions_mode == 0o700
    assert settings.STORAGES["vehicle_images"]["OPTIONS"]["location"] == settings.VEHICLE_IMAGE_ROOT


def test_storage_alias_is_replaceable_without_filesystem_dependencies(tmp_path):
    assert "vehicle_images" in settings.STORAGES
    config = {**settings.STORAGES, "vehicle_images": {
        "BACKEND": "django.core.files.storage.InMemoryStorage",
    }}
    with override_settings(STORAGES=config):
        storage = import_module("crm.inventory.image_storage").vehicle_image_storage()
        key = storage.save("vehicle-images/probe.jpg", ContentFile(b"probe"))
        assert storage.open(key).read() == b"probe"
        assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("filename", ["../../outside.png", r"C:\secret\photo.webp", "photo.jpg.php", "file:stream", "same.jpg"])
def test_upload_keys_ignore_original_names(image_factory, filename):
    image = image_factory()
    for field_name, basename in [("image", "master.jpg"), ("thumbnail", "thumbnail.jpg")]:
        field = image._meta.get_field(field_name)
        first = field.generate_filename(image, filename)
        second = field.generate_filename(image, filename)
        assert first != second
        assert re.fullmatch(rf"vehicle-images/{image.id.hex}/[0-9a-f]{{32}}/{re.escape(basename)}", first)
        assert ".." not in first and "\\" not in first and ":" not in first


@pytest.mark.parametrize("url", ["/media/probe.jpg", "/api/vehicles/1/images/", "/api/vehicles/1/images/upload/"])
def test_no_upload_or_public_media_route_exists(url):
    with pytest.raises(Resolver404):
        resolve(url)
