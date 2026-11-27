from io import BytesIO
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.core.files.storage import storages
from django.db.models import F

from crm.models import Store, StoreMembership, Vehicle, VehicleImage, ImageUploadReceipt, ImageDeletionJob


pytestmark = pytest.mark.django_db


@pytest.fixture
def gallery_context(django_user_model, settings, tmp_path):
    settings.STORAGES = {**settings.STORAGES, "vehicle_images": {
        "BACKEND": "crm.inventory.image_storage.PrivateFileSystemStorage", "OPTIONS": {"location": str(tmp_path)},
    }}
    manager = django_user_model.objects.create_user(username="gallery-manager")
    seller = django_user_model.objects.create_user(username="gallery-seller")
    outsider = django_user_model.objects.create_user(username="gallery-outsider", is_superuser=True)
    store = Store.objects.create(name="Galeria A", slug="gallery-a")
    other = Store.objects.create(name="Galeria B", slug="gallery-b")
    StoreMembership.objects.create(user=manager, store=store, role="manager")
    StoreMembership.objects.create(user=seller, store=store, role="seller")
    vehicle = Vehicle.objects.create(store=store, brand="Toyota", model="Corolla", year=2022, mileage=0, price="1.00")
    foreign = Vehicle.objects.create(store=other, brand="Ford", model="Ka", year=2020, mileage=0, price="1.00")
    return manager, seller, outsider, vehicle, foreign


def client_for(user):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)
    token = client.get("/api/auth/session/").json()["csrfToken"]
    return client, token


def photo(color="red"):
    stream = BytesIO()
    Image.new("RGB", (96, 64), color).save(stream, format="PNG")
    return SimpleUploadedFile("photo.png", stream.getvalue(), content_type="image/png")


def url(vehicle):
    return f"/api/vehicles/{vehicle.pk}/images/"


def etag(vehicle, revision):
    return f'"vehicle-{vehicle.pk}-images-{revision}"'


def upload(client, token, vehicle, revision=0, key=None, color="red"):
    return client.post(url(vehicle), {"image": photo(color)}, format="multipart",
                       HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, revision),
                       HTTP_IDEMPOTENCY_KEY=key or str(uuid4()))


def test_gallery_starts_empty_and_reports_permission_and_revision(gallery_context):
    manager, seller, _, vehicle, _ = gallery_context
    client, _ = client_for(manager)
    response = client.get(url(vehicle))
    assert response.status_code == 200
    data = response.json()
    assert data["vehicle"] == vehicle.pk and data["revision"] == 0
    assert data["count"] == 0 and data["images"] == [] and data["can_manage"] is True
    assert data["limits"]["max_images"] == 30
    assert response["ETag"] == etag(vehicle, 0)
    client, _ = client_for(seller)
    assert client.get(url(vehicle)).json()["can_manage"] is False


def test_upload_is_private_processed_and_idempotent(gallery_context):
    manager, seller, outsider, vehicle, foreign = gallery_context
    client, token = client_for(manager)
    key = str(uuid4())
    response = upload(client, token, vehicle, key=key)
    assert response.status_code == 201, response.data
    data = response.json()
    assert data["count"] == 1 and data["revision"] == 1
    image = data["images"][0]
    assert image["is_cover"] is True and image["position"] == 0
    assert image["content_type"] == "image/jpeg"
    assert "image" not in image and "thumbnail" not in image
    assert image["master_url"].startswith(url(vehicle))
    content = client.get(image["master_url"])
    assert content.status_code == 200
    assert content["Content-Type"] == "image/jpeg"
    assert content["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in content["Cache-Control"]
    decoded = Image.open(BytesIO(b"".join(content.streaming_content)))
    assert decoded.format == "JPEG" and decoded.size == (96, 64)
    head = client.head(image["thumbnail_url"])
    assert head.status_code == 200 and head.content == b""
    replay = upload(client, token, vehicle, revision=0, key=key)
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    assert replay.json()["count"] == 1 and replay.json()["revision"] == 1
    assert upload(client, token, vehicle, revision=1, key=key, color="blue").status_code == 409
    seller_client, seller_token = client_for(seller)
    assert seller_client.get(image["thumbnail_url"]).status_code == 200
    assert upload(seller_client, seller_token, vehicle, revision=1).status_code == 403
    outsider_client, _ = client_for(outsider)
    assert outsider_client.get(url(vehicle)).status_code == 404
    assert outsider_client.get(image["master_url"]).status_code == 404
    assert client.get(image["master_url"].replace(f"/{vehicle.pk}/images/", f"/{foreign.pk}/images/")).status_code == 404
    assert APIClient().get(image["master_url"]).status_code == 403


def test_cover_order_delete_promotes_and_releases_quota(gallery_context):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    key = str(uuid4())
    first = upload(client, token, vehicle, key=key).json()["images"][0]
    second = upload(client, token, vehicle, revision=1, color="blue").json()["images"][1]
    response = client.patch(url(vehicle) + "order/", {"image_ids": [second["id"], first["id"]]}, format="json",
                            HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 2))
    assert response.status_code == 200, response.data
    assert [image["id"] for image in response.json()["images"]] == [second["id"], first["id"]]
    response = client.patch(url(vehicle) + second["id"] + "/", {"is_cover": True}, format="json",
                            HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 3))
    assert response.status_code == 200
    assert [image["id"] for image in response.json()["images"] if image["is_cover"]] == [second["id"]]
    response = client.delete(url(vehicle) + second["id"] + "/", HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 4))
    assert response.status_code == 200, response.data
    assert response.json()["count"] == 1 and response.json()["revision"] == 5
    assert response.json()["images"][0]["id"] == first["id"]
    assert response.json()["images"][0]["is_cover"] is True
    assert response.json()["images"][0]["position"] == 0
    assert client.get(second["master_url"]).status_code == 404
    response = client.delete(url(vehicle) + first["id"] + "/", HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 5))
    assert response.status_code == 200 and response.json()["images"] == []
    assert response.json()["usage"]["used_bytes"] == 0
    assert upload(client, token, vehicle, revision=0, key=key).status_code == 410


@pytest.mark.parametrize("header,status", [(None, 428), ('"vehicle-1-images-999"', 412), ("*", 412), ("invalid", 412)])
def test_upload_requires_valid_current_precondition(gallery_context, header, status):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    headers = {"HTTP_IF_MATCH": header} if header is not None else {}
    response = client.post(url(vehicle), {"image": photo()}, format="multipart", HTTP_X_CSRFTOKEN=token,
                           HTTP_IDEMPOTENCY_KEY=str(uuid4()), **headers)
    assert response.status_code == status
    assert VehicleImage.objects.count() == 0


def test_write_operations_require_csrf_and_do_not_accept_internal_fields(gallery_context):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    assert client.post(url(vehicle), {"image": photo()}, format="multipart",
                       HTTP_IF_MATCH=etag(vehicle, 0), HTTP_IDEMPOTENCY_KEY=str(uuid4())).status_code == 403
    assert client.post(url(vehicle), {"image": photo(), "store": 999}, format="multipart",
                       HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 0), HTTP_IDEMPOTENCY_KEY=str(uuid4())).status_code == 400
    assert client.post(url(vehicle), {"image": photo()}, format="multipart",
                       HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 0)).status_code == 400
    created = upload(client, token, vehicle).json()["images"][0]
    detail = url(vehicle) + created["id"] + "/"
    for method, target, body in [("patch", detail, {"is_cover": True}),
                                 ("patch", url(vehicle) + "order/", {"image_ids": [created["id"]]}),
                                 ("delete", detail, {})]:
        assert getattr(client, method)(target, body, format="json", HTTP_IF_MATCH=etag(vehicle, 1)).status_code == 403
    for body in [{"is_cover": False}, {"is_cover": True, "position": 99}, {"store": 99}]:
        assert client.patch(detail, body, format="json", HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 1)).status_code == 400
    assert client.get(created["master_url"] + "&variant=../anything").status_code == 400


def test_second_multipart_file_is_rejected_before_any_image_is_created(gallery_context):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    response = client.post(url(vehicle), {"image": [photo(), photo("blue")]}, format="multipart",
                           HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 0), HTTP_IDEMPOTENCY_KEY=str(uuid4()))
    assert response.status_code == 400
    assert VehicleImage.objects.count() == 0
    assert ImageUploadReceipt.objects.count() == 0


def test_real_file_size_limit_and_rate_limit_are_applied(gallery_context, settings):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, "max_upload_bytes": 10}
    assert upload(client, token, vehicle).status_code == 413
    assert not VehicleImage.objects.exists()
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, "max_upload_bytes": 20 * 1024**2}
    settings.VEHICLE_IMAGE_RUNTIME = {**settings.VEHICLE_IMAGE_RUNTIME, "uploads_per_user_minute": 0}
    response = upload(client, token, vehicle)
    assert response.status_code == 429
    assert response["Retry-After"] == "60"


def test_store_specific_quota_count_limit_and_usage_are_enforced(gallery_context, settings):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    Store.objects.filter(pk=vehicle.store_id).update(image_quota_bytes=1)
    response = upload(client, token, vehicle)
    assert response.status_code == 400
    assert not VehicleImage.objects.exists()
    vehicle.store.refresh_from_db()
    assert vehicle.store.image_bytes_used == 0
    vehicle.refresh_from_db()
    assert vehicle.images_version == 0
    Store.objects.filter(pk=vehicle.store_id).update(image_quota_bytes=None)
    created = upload(client, token, vehicle)
    assert created.status_code == 201
    image = created.json()["images"][0]
    assert created.json()["usage"]["used_bytes"] == image["byte_size"]
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, "max_images_per_vehicle": 1}
    assert upload(client, token, vehicle, revision=1).status_code == 400
    assert vehicle.images.count() == 1


def test_order_rejects_missing_duplicate_and_foreign_ids_atomically(gallery_context):
    manager, _, _, vehicle, foreign = gallery_context
    client, token = client_for(manager)
    image_id = upload(client, token, vehicle).json()["images"][0]["id"]
    for ids in [[], [image_id, image_id], [str(uuid4())], [image_id, str(uuid4())]]:
        response = client.patch(url(vehicle) + "order/", {"image_ids": ids}, format="json",
                                HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 1))
        assert response.status_code == 400
        vehicle.refresh_from_db()
        assert vehicle.images_version == 1
    assert client.patch(url(foreign) + image_id + "/", {"is_cover": True}, format="json",
                        HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(foreign, 0)).status_code == 404
    assert client.delete(url(vehicle) + str(uuid4()) + "/", HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 1)).status_code == 404
    assert client.delete(url(vehicle) + image_id + "/", HTTP_X_CSRFTOKEN=token, HTTP_IF_MATCH=etag(vehicle, 0)).status_code == 412


def test_revoked_membership_cannot_replay_upload(gallery_context):
    manager, seller, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    key = str(uuid4())
    image = upload(client, token, vehicle, key=key).json()["images"][0]
    StoreMembership.objects.filter(user=manager, store=vehicle.store).update(role="seller")
    assert upload(client, token, vehicle, key=key).status_code == 403
    assert client.get(image["master_url"]).status_code == 200
    StoreMembership.objects.filter(user=manager, store=vehicle.store).delete()
    assert upload(client, token, vehicle, key=key).status_code == 404
    assert client.get(image["thumbnail_url"]).status_code == 404
    seller_client, seller_token = client_for(seller)
    for method, target, data in [("patch", url(vehicle) + image["id"] + "/", {"is_cover": True}),
                                  ("patch", url(vehicle) + "order/", {"image_ids": [image["id"]]}),
                                  ("delete", url(vehicle) + image["id"] + "/", {})]:
        assert getattr(seller_client, method)(target, data, format="json", HTTP_X_CSRFTOKEN=seller_token,
                                            HTTP_IF_MATCH=etag(vehicle, 1)).status_code == 403


def test_stock_cover_summary_has_bounded_queries_and_no_internal_keys(gallery_context):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    first = upload(client, token, vehicle).json()["images"][0]
    with CaptureQueriesContext(connection) as baseline:
        data = client.get("/api/vehicles/").json()
    assert data["results"][0]["images_count"] == 1
    assert data["results"][0]["cover_image"]["id"] == first["id"]
    assert "master_url" not in data["results"][0]["cover_image"]
    for index in range(12):
        other = Vehicle.objects.create(store=vehicle.store, brand="Ford", model=f"Ka {index}", year=2020, mileage=0, price="1.00")
        VehicleImage.objects.create(vehicle=other, image=f"vehicle-images/test/{index}.jpg", thumbnail=f"vehicle-images/test/t{index}.jpg",
                                    is_cover=True, position=0, width=100, height=50, byte_size=100, sha256="a" * 64)
    with CaptureQueriesContext(connection) as expanded:
        response = client.get("/api/vehicles/")
    assert response.status_code == 200
    assert len(expanded) <= len(baseline) + 1
    assert response.json()["count"] == 13


def test_missing_content_returns_404_without_exposing_storage_path(gallery_context):
    manager, _, _, vehicle, _ = gallery_context
    client, token = client_for(manager)
    data = upload(client, token, vehicle).json()["images"][0]
    image = VehicleImage.objects.get(pk=data["id"])
    storages["vehicle_images"].delete(str(image.image))
    response = client.get(data["master_url"])
    assert response.status_code == 404
    assert "vehicle-images" not in str(response.data)


def test_commercial_edit_preserves_gallery_revision_loaded_after_instance(gallery_context):
    from crm.inventory.serializers import VehicleSerializer

    _, _, _, vehicle, _ = gallery_context
    stale = Vehicle.objects.get(pk=vehicle.pk)
    Vehicle.objects.filter(pk=vehicle.pk).update(images_version=F("images_version") + 3)
    serializer = VehicleSerializer(stale, data={"price": "2.00"}, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    vehicle.refresh_from_db()
    assert vehicle.price == 2 and vehicle.images_version == 3
