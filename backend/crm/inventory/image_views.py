from django.conf import settings
from django.core.files.storage import storages
from django.http import FileResponse, HttpResponse
from django.utils.cache import patch_vary_headers
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from . import image_services as service
from .models import VehicleImage


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if set(data) - set(self.fields):
            raise ValidationError({"detail": "Há campos não permitidos nesta operação."})
        return super().to_internal_value(data)


class UploadSerializer(StrictSerializer):
    image = serializers.FileField()


class CoverSerializer(StrictSerializer):
    is_cover = serializers.BooleanField()

    def validate_is_cover(self, value):
        if not value:
            raise serializers.ValidationError("Selecione a nova capa; uma galeria não vazia precisa de uma capa.")
        return value


class OrderSerializer(StrictSerializer):
    image_ids = serializers.ListField(child=serializers.UUIDField())

    def validate_image_ids(self, value):
        if len(value) > settings.VEHICLE_IMAGE_POLICY["max_images_per_vehicle"]:
            raise serializers.ValidationError("A lista excede o limite de imagens do veículo.")
        return value


class GalleryViewBase(APIView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        patch_vary_headers(response, ["Cookie"])
        if response.status_code in (429, 503):
            response["Retry-After"] = "5" if response.status_code == 503 else "60"
        return response

    def gallery_response(self, request, vehicle_id, status=200, **extra):
        data = {**service.gallery_data(request.user, vehicle_id), **extra}
        response = Response(data, status=status)
        response["ETag"] = service.gallery_etag(vehicle_id, data["revision"])
        return response


class VehicleImagesView(GalleryViewBase):
    parser_classes = [MultiPartParser]

    def get(self, request, vehicle_id):
        return self.gallery_response(request, vehicle_id)

    def post(self, request, vehicle_id):
        service.authorized_vehicle(request.user, vehicle_id, write=True)
        data = request.data
        error = getattr(request._request, "vehicle_image_upload_error", None)
        if error is not None:
            from .image_operations import GalleryError
            raise GalleryError(error.message, error.status_code, "upload_ingress")
        payload = UploadSerializer(data=data)
        payload.is_valid(raise_exception=True)
        image_id, replayed = service.upload_image(request.user, vehicle_id, payload.validated_data["image"],
                                                 request.headers.get("If-Match"), request.headers.get("Idempotency-Key"))
        return self.gallery_response(request, vehicle_id, status=200 if replayed else 201,
                                     uploaded_image_id=str(image_id), replayed=replayed)


class VehicleImageView(GalleryViewBase):
    parser_classes = [JSONParser]

    def patch(self, request, vehicle_id, image_id):
        service.authorized_vehicle(request.user, vehicle_id, write=True)
        payload = CoverSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        service.set_cover(request.user, vehicle_id, image_id, request.headers.get("If-Match"))
        return self.gallery_response(request, vehicle_id)

    def delete(self, request, vehicle_id, image_id):
        service.delete_image(request.user, vehicle_id, image_id, request.headers.get("If-Match"))
        return self.gallery_response(request, vehicle_id)


class VehicleImageOrderView(GalleryViewBase):
    parser_classes = [JSONParser]

    def patch(self, request, vehicle_id):
        service.authorized_vehicle(request.user, vehicle_id, write=True)
        payload = OrderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        service.reorder_images(request.user, vehicle_id, payload.validated_data["image_ids"], request.headers.get("If-Match"))
        return self.gallery_response(request, vehicle_id)


class VehicleImageContentView(GalleryViewBase):
    def get(self, request, vehicle_id, image_id):
        service.authorized_vehicle(request.user, vehicle_id)
        image = VehicleImage.objects.filter(pk=image_id, vehicle_id=vehicle_id).first()
        if image is None:
            raise NotFound("Imagem não encontrada.")
        variant = request.query_params.get("variant", "master")
        if variant not in {"master", "thumbnail"}:
            raise ValidationError({"variant": "Escolha master ou thumbnail."})
        key = str(image.image if variant == "master" else image.thumbnail)
        storage = storages["vehicle_images"]
        try:
            stream = storage.open(key, "rb")
        except FileNotFoundError:
            raise NotFound("O arquivo desta imagem está indisponível.")
        except OSError as error:
            from .image_operations import GalleryError
            raise GalleryError("O armazenamento das imagens está temporariamente indisponível.", 503, "storage_unavailable") from error
        return FileResponse(stream, content_type="image/jpeg")

    def head(self, request, vehicle_id, image_id):
        response = self.get(request, vehicle_id, image_id)
        headers = dict(response.headers)
        response.close()
        return HttpResponse(headers=headers)
