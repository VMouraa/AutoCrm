from hashlib import sha256
from io import BytesIO
from struct import pack
from time import monotonic

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, PngImagePlugin, TiffImagePlugin

from crm.inventory import image_processing
from crm.inventory.image_processing import (
    ImageProcessingError,
    ImageProcessingUnavailableError,
    ImageUploadTooLargeError,
    ProcessingBusyError,
    hash_vehicle_upload,
    process_vehicle_image,
)


def image_bytes(file_format, size=(48, 32), mode="RGB", color="blue", **options):
    with Image.new(mode, size, color) as source, BytesIO() as output:
        source.save(output, format=file_format, **options)
        return output.getvalue()


@pytest.mark.parametrize("file_format,mime", [
    ("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp"),
])
def test_reencodes_supported_files_using_content_instead_of_filename(file_format, mime):
    source = image_bytes(file_format)
    upload = SimpleUploadedFile("cliente.pdf", source, content_type=mime)

    result = process_vehicle_image(upload)

    assert (result.width, result.height) == (48, 32)
    assert result.byte_size == len(result.master) + len(result.thumbnail)
    assert result.sha256 == sha256(result.master).hexdigest()
    assert result.input_sha256 == sha256(source).hexdigest()
    for variant in (result.master, result.thumbnail):
        with Image.open(BytesIO(variant)) as image:
            image.load()
            assert (image.format, image.mode, image.size) == ("JPEG", "RGB", (48, 32))


def test_constrains_both_variants_and_retains_aspect_ratio():
    upload = SimpleUploadedFile("foto.png", image_bytes("PNG", (3000, 1500)), "image/png")

    result = process_vehicle_image(upload)

    assert (result.width, result.height) == (2560, 1280)
    with Image.open(BytesIO(result.thumbnail)) as thumbnail:
        assert thumbnail.size == (480, 240)


def test_flattens_transparency_to_white():
    source = image_bytes("PNG", mode="RGBA", color=(255, 0, 0, 0))

    result = process_vehicle_image(SimpleUploadedFile("foto.png", source, "image/png"))

    with Image.open(BytesIO(result.master)) as image:
        assert image.getpixel((24, 16)) == (255, 255, 255)


def test_preserves_tones_when_normalizing_16_bit_grayscale():
    source = image_bytes("PNG", mode="I;16", color=32768)

    result = process_vehicle_image(SimpleUploadedFile("foto.png", source, "image/png"))

    with Image.open(BytesIO(result.master)) as image:
        assert image.getpixel((24, 16)) == (128, 128, 128)


def test_applies_exif_orientation_and_discards_private_metadata():
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "Private author"
    exif[34853] = {1: "N", 2: (TiffImagePlugin.IFDRational(40), 0, 0)}
    source = image_bytes(
        "JPEG", exif=exif, comment=b"private comment", icc_profile=b"private profile",
        xmp=b"<x:xmpmeta>Private metadata</x:xmpmeta>",
    )

    result = process_vehicle_image(SimpleUploadedFile("orientada.jpg", source, "image/jpeg"))

    assert (result.width, result.height) == (32, 48)
    for variant in (result.master, result.thumbnail):
        assert variant != source
        with Image.open(BytesIO(variant)) as image:
            assert image.size == (32, 48)
            assert not image.getexif()
            assert {"exif", "icc_profile", "comment", "xmp"}.isdisjoint(image.info)


@pytest.mark.parametrize("file_format", ["GIF", "TIFF", "BMP"])
def test_rejects_unsupported_content_even_with_jpeg_name_and_mime(file_format):
    upload = SimpleUploadedFile("falsa.jpg", image_bytes(file_format), content_type="image/jpeg")

    with pytest.raises(ImageProcessingError, match="JPEG.*PNG.*WebP"):
        process_vehicle_image(upload)


def test_rejects_supported_image_with_inconsistent_specific_mime():
    upload = SimpleUploadedFile("falsa.jpg", image_bytes("PNG"), content_type="image/jpeg")

    with pytest.raises(ImageProcessingError, match="tipo informado"):
        process_vehicle_image(upload)


@pytest.mark.parametrize("source", [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"corrompido"])
def test_rejects_corrupt_and_non_image_content(source):
    with pytest.raises(ImageProcessingError):
        process_vehicle_image(SimpleUploadedFile("falsa.jpg", source, content_type="image/jpeg"))


@pytest.mark.parametrize("file_format", ["JPEG", "PNG", "WEBP"])
def test_rejects_truncated_images(file_format):
    source = image_bytes(file_format)

    with pytest.raises(ImageProcessingError):
        process_vehicle_image(SimpleUploadedFile("truncada", source[:len(source) // 2], "application/octet-stream"))


def test_rejects_png_with_missing_final_checksum():
    source = image_bytes("PNG")

    with pytest.raises(ImageProcessingError):
        process_vehicle_image(SimpleUploadedFile("truncada.png", source[:-2], "image/png"))


@pytest.mark.parametrize("file_format", ["PNG", "WEBP"])
def test_rejects_animations(file_format):
    with Image.new("RGB", (48, 32), "red") as second:
        source = image_bytes(file_format, save_all=True, append_images=[second], duration=150)

    with pytest.raises(ImageProcessingError, match="animadas"):
        process_vehicle_image(SimpleUploadedFile("animada", source, "application/octet-stream"))


def test_rejects_single_frame_apng():
    metadata = PngImagePlugin.PngInfo()
    metadata.add(b"acTL", pack("!II", 1, 0))
    metadata.add(b"fcTL", pack("!IIIIIHHBB", 0, 48, 32, 0, 0, 1, 10, 0, 0))
    source = image_bytes("PNG", pnginfo=metadata)

    with pytest.raises(ImageProcessingError, match="animadas"):
        process_vehicle_image(SimpleUploadedFile("animada.png", source, "image/png"))


@pytest.mark.parametrize("policy_override,expected", [
    ({"max_input_side": 47}, "dimensões"),
    ({"max_pixels": 1300}, "pixels"),
    ({"max_pixels": 500}, "pixels"),
])
def test_rejects_excessive_side_and_decompression_bomb_dimensions(settings, policy_override, expected):
    settings.VEHICLE_IMAGE_POLICY = {**settings.VEHICLE_IMAGE_POLICY, **policy_override}

    with pytest.raises(ImageProcessingError, match=expected):
        process_vehicle_image(SimpleUploadedFile("grande.png", image_bytes("PNG")))


def test_hashes_original_bytes_and_rewinds_upload():
    source = image_bytes("PNG")
    upload = SimpleUploadedFile("foto.png", source)
    upload.read(12)

    assert hash_vehicle_upload(upload) == sha256(source).hexdigest()
    assert upload.tell() == 0


def test_counts_actual_bytes_when_declared_size_underreports(settings):
    source = image_bytes("PNG")
    settings.VEHICLE_IMAGE_POLICY = {
        **settings.VEHICLE_IMAGE_POLICY, "max_upload_bytes": len(source) - 1,
    }
    upload = SimpleUploadedFile("grande.png", source)
    upload.size = 1

    with pytest.raises(ImageUploadTooLargeError):
        process_vehicle_image(upload)
    with pytest.raises(ImageUploadTooLargeError):
        hash_vehicle_upload(upload)
    assert upload.tell() == 0


def test_rejects_empty_upload():
    with pytest.raises(ImageProcessingError, match="vazio"):
        process_vehicle_image(SimpleUploadedFile("vazia.png", b""))


def test_terminates_slow_worker_and_cleans_temporary_sources(settings, tmp_path, monkeypatch):
    worker = tmp_path / "slow_worker.py"
    worker.write_text("from time import sleep\nsleep(30)\n", encoding="utf-8")
    monkeypatch.setattr(image_processing, "_WORKER", worker)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    settings.VEHICLE_IMAGE_RUNTIME = {
        **settings.VEHICLE_IMAGE_RUNTIME, "process_timeout_seconds": 0.5,
    }
    started = monotonic()

    with pytest.raises(ImageProcessingUnavailableError, match="tempo"):
        process_vehicle_image(SimpleUploadedFile("foto.png", image_bytes("PNG")))

    assert monotonic() - started < 10
    assert list(tmp_path.iterdir()) == [worker]


def test_releases_processing_slot_after_failure(settings, monkeypatch):
    settings.VEHICLE_IMAGE_RUNTIME = {
        **settings.VEHICLE_IMAGE_RUNTIME, "max_concurrent_processing": 1,
    }
    upload = SimpleUploadedFile("foto.png", image_bytes("PNG"), "application/octet-stream")
    real_run_worker = image_processing._run_worker

    def run_with_competing_request(*args, **kwargs):
        with pytest.raises(ProcessingBusyError):
            process_vehicle_image(upload)
        raise ImageProcessingUnavailableError("Limite de teste")

    monkeypatch.setattr(image_processing, "_run_worker", run_with_competing_request)
    with pytest.raises(ImageProcessingUnavailableError):
        process_vehicle_image(upload)
    monkeypatch.setattr(image_processing, "_run_worker", real_run_worker)

    assert process_vehicle_image(upload).width == 48


def test_enforces_worker_memory_budget(settings):
    source = image_bytes("PNG", (4000, 3500))
    upload = SimpleUploadedFile("foto.png", source, "image/png")
    assert process_vehicle_image(upload).width == 2560
    settings.VEHICLE_IMAGE_RUNTIME = {
        **settings.VEHICLE_IMAGE_RUNTIME, "process_memory_bytes": 64 * 1024**2,
    }

    with pytest.raises(ImageProcessingError):
        process_vehicle_image(upload)


def test_processes_transparent_webp_at_the_pixel_limit():
    source = image_bytes(
        "WEBP", size=(8000, 6250), mode="RGBA", color=(10, 20, 30, 90),
        lossless=True, method=0,
    )

    result = process_vehicle_image(SimpleUploadedFile("foto.webp", source, "image/webp"))

    assert (result.width, result.height) == (2560, 2000)
