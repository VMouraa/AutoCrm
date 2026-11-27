import pytest
from django.apps import apps
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory
from django.urls import reverse

from crm.models import Store, Vehicle


pytestmark = pytest.mark.django_db


@pytest.fixture
def context(django_user_model):
    user = django_user_model.objects.create_superuser(username="image-admin", email="admin@example.com")
    store = Store.objects.create(name="Original", slug="image-admin-original")
    other = Store.objects.create(name="Outra", slug="image-admin-other")
    vehicle = Vehicle.objects.create(store=store, brand="Toyota", model="Corolla", year=2022,
                                     mileage=100, price="100000.00")
    request = RequestFactory().get("/admin/")
    request.user = user
    return user, vehicle, other, request, admin.site._registry[Vehicle]


def add_image(vehicle):
    image_model = apps.all_models["crm"].get("vehicleimage")
    assert image_model is not None, "VehicleImage deve existir."
    return image_model.objects.create(vehicle=vehicle, image="private/master.jpg", thumbnail="private/thumb.jpg",
                                       position=0, width=1600, height=900, byte_size=1000,
                                       content_type="image/jpeg", sha256="a" * 64)


def payload(vehicle, store):
    return {"store": store.pk, "brand": vehicle.brand, "model": vehicle.model, "trim": "",
            "year": vehicle.year, "mileage": vehicle.mileage, "transmission": "", "fuel": "",
            "price": "100000.00", "status": "reserved", "stock_type": "owned", "source": "manual",
            "external_id": "", "images_version": 99, "_save": "Salvar"}


def test_gallery_is_not_registered_or_exposed_as_admin_inline(context):
    _, vehicle, _, request, model_admin = context
    model = apps.all_models["crm"].get("vehicleimage")
    assert model is not None
    assert model not in admin.site._registry
    assert not model_admin.get_inline_instances(request, vehicle)
    assert "images_version" in model_admin.get_readonly_fields(request, vehicle)


def test_admin_keeps_transfer_and_delete_available_without_images(context, client):
    user, vehicle, other, request, model_admin = context
    assert "store" not in model_admin.get_readonly_fields(request, vehicle)
    assert model_admin.has_delete_permission(request, vehicle)
    client.force_login(user)
    response = client.post(reverse("admin:crm_vehicle_change", args=[vehicle.pk]), payload(vehicle, other))
    assert response.status_code == 302
    vehicle.refresh_from_db()
    assert vehicle.store_id == other.pk
    assert vehicle.status == "reserved"
    assert vehicle.images_version == 0
    response = client.post(reverse("admin:crm_vehicle_delete", args=[vehicle.pk]), {"post": "yes"})
    assert response.status_code == 302
    assert not Vehicle.objects.filter(pk=vehicle.pk).exists()


def test_admin_ignores_crafted_store_change_when_images_exist(context, client):
    user, vehicle, other, request, model_admin = context
    original_store = vehicle.store_id
    add_image(vehicle)
    assert "store" in model_admin.get_readonly_fields(request, vehicle)
    assert not model_admin.has_delete_permission(request, vehicle)
    client.force_login(user)
    response = client.post(reverse("admin:crm_vehicle_change", args=[vehicle.pk]), payload(vehicle, other))
    assert response.status_code == 302
    vehicle.refresh_from_db()
    assert vehicle.store_id == original_store
    assert vehicle.status == "reserved"
    assert vehicle.images_version == 0
    response = client.post(reverse("admin:crm_vehicle_delete", args=[vehicle.pk]), {"post": "yes"})
    assert response.status_code == 403
    assert Vehicle.objects.filter(pk=vehicle.pk).exists()


def test_admin_save_model_rechecks_transfer_even_if_form_was_previously_open(context):
    _, vehicle, other, request, model_admin = context
    original_store = vehicle.store_id
    add_image(vehicle)
    vehicle.store = other
    with pytest.raises(PermissionDenied):
        model_admin.save_model(request, vehicle, None, change=True)
    vehicle.refresh_from_db()
    assert vehicle.store_id == original_store


def test_admin_bulk_delete_blocks_entire_selection_when_one_vehicle_has_images(context, client):
    user, vehicle, other, request, model_admin = context
    add_image(vehicle)
    empty = Vehicle.objects.create(store=other, brand="Ford", model="Ka", year=2020, mileage=0, price="1.00")
    selected = Vehicle.objects.filter(pk__in=[vehicle.pk, empty.pk])
    assert model_admin.get_deleted_objects(selected, request)[3]
    with pytest.raises(PermissionDenied):
        model_admin.delete_queryset(request, selected)
    client.force_login(user)
    response = client.post(reverse("admin:crm_vehicle_changelist"), {
        "action": "delete_selected", "_selected_action": [vehicle.pk, empty.pk], "post": "yes",
    })
    assert response.status_code == 200
    assert selected.count() == 2
