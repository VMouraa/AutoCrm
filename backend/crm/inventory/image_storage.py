"""Private storage and server-generated keys; no upload/serving API lives here."""
from uuid import UUID, uuid4

from django.core.files.storage import FileSystemStorage, storages
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateFileSystemStorage(FileSystemStorage):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("file_permissions_mode", 0o600)
        kwargs.setdefault("directory_permissions_mode", 0o700)
        super().__init__(*args, **kwargs)

    def url(self, name):
        raise ValueError("Arquivos privados não possuem URL pública.")

    def generate_filename(self, filename):
        # Django's default normalizes to backslashes on Windows; keys must stay portable.
        return super().generate_filename(filename).replace("\\", "/")


def vehicle_image_storage():
    """Resolve the configured alias without tying domain code to local paths."""
    return storages["vehicle_images"]


def _key(instance, basename):
    image_id = UUID(str(instance.pk)).hex
    return f"vehicle-images/{image_id}/{uuid4().hex}/{basename}"


def vehicle_image_key(instance, filename):
    # Never reuse any part of the client-supplied name, including its extension.
    return _key(instance, "master.jpg")


def vehicle_thumbnail_key(instance, filename):
    return _key(instance, "thumbnail.jpg")
