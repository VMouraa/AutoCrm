from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import JsonResponse
from django.test import Client, RequestFactory
from django.urls import path
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from crm.inventory.image_uploads import VehicleImageUploadMiddleware


GALLERY_UPLOAD_URL = "/api/vehicles/1/images/"


class MultipartProbe(APIView):
    authentication_classes = []
    permission_classes = []
    parser_classes = [MultiPartParser]

    def post(self, request):
        sizes = [upload.size for _, files in request.FILES.lists() for upload in files]
        return Response({"sizes": sizes})


urlpatterns = [
    path(GALLERY_UPLOAD_URL.lstrip("/"), MultipartProbe.as_view()),
    path("unrelated/", MultipartProbe.as_view()),
]


def upload_client(settings, max_upload_bytes=32):
    settings.ROOT_URLCONF = __name__
    settings.MIDDLEWARE = ["crm.inventory.image_uploads.VehicleImageUploadMiddleware"]
    settings.VEHICLE_IMAGE_POLICY = {
        **settings.VEHICLE_IMAGE_POLICY, "max_upload_bytes": max_upload_bytes,
    }
    return Client()


def test_passes_one_file_at_the_exact_limit(settings):
    response = upload_client(settings).post(GALLERY_UPLOAD_URL, {
        "image": SimpleUploadedFile("foto.jpg", b"x" * 32),
    })

    assert response.status_code == 200
    assert response.json()["sizes"] == [32]


def test_rejects_actual_file_size_even_when_part_length_underreports(settings):
    client = upload_client(settings)
    body = (
        b'--boundary\r\nContent-Disposition: form-data; name="image"; filename="foto.jpg"\r\n'
        b'Content-Type: image/jpeg\r\nContent-Length: 1\r\n\r\n'
        + b"x" * 33 + b"\r\n--boundary--\r\n"
    )

    response = client.post(GALLERY_UPLOAD_URL, body, content_type="multipart/form-data; boundary=boundary")

    assert response.status_code == 413
    assert response.json()["image"]


def test_stops_request_with_oversized_declared_content_length_before_view(settings):
    client = upload_client(settings)

    response = client.post(
        GALLERY_UPLOAD_URL, b"", content_type="multipart/form-data; boundary=boundary", CONTENT_LENGTH=1_000_000,
    )

    assert response.status_code == 413
    assert response.json()["image"]
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"


def test_rejects_second_file_in_another_field(settings):
    response = upload_client(settings).post(GALLERY_UPLOAD_URL, {
        "image": SimpleUploadedFile("foto.jpg", b"primeira"),
        "other": SimpleUploadedFile("outra.jpg", b"segunda"),
    })

    assert response.status_code == 400
    assert response.json()["image"]


def test_keeps_malformed_multipart_as_bad_request(settings):
    response = upload_client(settings).post(
        GALLERY_UPLOAD_URL, b"incomplete multipart", content_type="multipart/form-data",
    )

    assert response.status_code == 400


def test_leaves_other_upload_routes_unaffected(settings):
    response = upload_client(settings).post("/unrelated/", {
        "images": [SimpleUploadedFile("foto.jpg", b"x" * 40), SimpleUploadedFile("outra.jpg", b"y")],
    })

    assert response.status_code == 200
    assert response.json()["sizes"] == [40, 1]


def test_rejects_spooled_body_when_declared_request_size_underreports(settings):
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, "max_upload_bytes": 32}
    request = RequestFactory().post(GALLERY_UPLOAD_URL, {}, CONTENT_LENGTH=20)
    # Django ASGI requests expose their already-buffered body as a seekable stream.
    request._stream = BytesIO(b"x" * 70_000)
    middleware = VehicleImageUploadMiddleware(lambda request: JsonResponse({"parsed": True}))

    response = middleware(request)

    assert response.status_code == 413
    assert request._stream.tell() == 0
