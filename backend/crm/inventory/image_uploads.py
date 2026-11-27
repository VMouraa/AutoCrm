"""Bound the gallery's multipart ingress before handing files to Django's upload storage."""

import os
import re
from typing import NamedTuple

from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import JsonResponse


_GALLERY_UPLOAD_PATH = re.compile(r"/api/vehicles/[0-9]+/images/")
_MULTIPART_OVERHEAD = 64 * 1024


class RejectedUpload(NamedTuple):
    status_code: int
    message: str


_FILE_TOO_LARGE = RejectedUpload(413, "O arquivo excede o tamanho máximo permitido.")
_BODY_TOO_LARGE = RejectedUpload(413, "A requisição de imagem excede o tamanho máximo permitido.")
_EXTRA_FILES = RejectedUpload(400, "Envie somente um arquivo de imagem por requisição.")
_BAD_LENGTH = RejectedUpload(400, "O tamanho declarado da requisição é inválido.")


def _rejection_response(error: RejectedUpload):
    return JsonResponse(
        {"image": [error.message]},
        status=error.status_code,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


class VehicleImageUploadHandler(FileUploadHandler):
    def __init__(self, request, max_upload_bytes: int):
        super().__init__(request)
        self.max_upload_bytes = max_upload_bytes
        self.file_started = False
        self.received_bytes = 0

    def _reject(self, error: RejectedUpload):
        self.request.vehicle_image_upload_error = error
        raise StopUpload(connection_reset=True)

    def new_file(self, *args, **kwargs):
        if self.file_started:
            self._reject(_EXTRA_FILES)
        self.file_started = True
        super().new_file(*args, **kwargs)

    def receive_data_chunk(self, raw_data, start):
        self.received_bytes += len(raw_data)
        if self.received_bytes > self.max_upload_bytes:
            self._reject(_FILE_TOO_LARGE)
        return raw_data

    def file_complete(self, file_size):
        return None


def _buffered_body_size(request) -> int:
    # WSGI limits streaming reads by Content-Length. ASGI exposes a seekable
    # buffer after receiving the body, so measure that buffer independently.
    stream = request._stream
    try:
        position = stream.tell()
        try:
            return stream.seek(0, os.SEEK_END)
        finally:
            stream.seek(position)
    except (AttributeError, OSError):
        return 0


class VehicleImageUploadMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method != "POST" or not _GALLERY_UPLOAD_PATH.fullmatch(request.path_info):
            return self.get_response(request)

        try:
            declared_size = int(request.META.get("CONTENT_LENGTH") or 0)
        except (TypeError, ValueError):
            return _rejection_response(_BAD_LENGTH)
        if declared_size < 0:
            return _rejection_response(_BAD_LENGTH)
        limit = settings.VEHICLE_IMAGE_POLICY["max_upload_bytes"]
        request_limit = limit + _MULTIPART_OVERHEAD
        if declared_size > request_limit or _buffered_body_size(request) > request_limit:
            return _rejection_response(_BODY_TOO_LARGE)

        request.upload_handlers.insert(0, VehicleImageUploadHandler(request, limit))
        response = self.get_response(request)
        error = getattr(request, "vehicle_image_upload_error", None)
        if error is not None and response.status_code not in (401, 403, error.status_code):
            return _rejection_response(error)
        return response
