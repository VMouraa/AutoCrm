"""Bounded upload staging and isolated conversion into private JPEG variants."""

import json
import logging
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import BinaryIO

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile


logger = logging.getLogger(__name__)
_WORKER = Path(__file__).with_name("image_processing_worker.py")
_READ_SIZE = 64 * 1024
_processing_lock = Lock()
_active_processing = 0


class ImageProcessingError(Exception):
    """An upload cannot be accepted or processed."""


class ImageUploadTooLargeError(ImageProcessingError):
    """The received content exceeds the file size limit."""


class ProcessingBusyError(ImageProcessingError):
    """All local image processing slots are in use."""


class ImageProcessingUnavailableError(ImageProcessingError):
    """The isolated processing service could not finish."""


@dataclass(frozen=True)
class ProcessedImage:
    master: bytes
    thumbnail: bytes
    width: int
    height: int
    byte_size: int
    sha256: str
    input_sha256: str


def _read_upload(uploaded_file: UploadedFile, maximum: int, destination: BinaryIO | None = None) -> str:
    if maximum < 1:
        raise ImageProcessingUnavailableError("O processamento de imagens está indisponível.")
    digest = sha256()
    received = 0
    uploaded_file.seek(0)
    try:
        while chunk := uploaded_file.read(min(_READ_SIZE, maximum + 1 - received)):
            received += len(chunk)
            if received > maximum:
                raise ImageUploadTooLargeError("O arquivo excede o tamanho máximo permitido.")
            digest.update(chunk)
            if destination is not None:
                destination.write(chunk)
    finally:
        uploaded_file.seek(0)
    if not received:
        raise ImageProcessingError("O arquivo está vazio.")
    return digest.hexdigest()


def hash_vehicle_upload(uploaded_file: UploadedFile) -> str:
    """Hash a bounded upload for idempotency checks without invoking a decoder."""
    try:
        return _read_upload(uploaded_file, settings.VEHICLE_IMAGE_POLICY["max_upload_bytes"])
    except OSError as exc:
        raise ImageProcessingUnavailableError("Não foi possível ler o arquivo enviado.") from exc


@contextmanager
def _processing_slot(limit: int):
    global _active_processing
    with _processing_lock:
        if _active_processing >= limit:
            raise ProcessingBusyError("O processamento de imagens está ocupado. Tente novamente.")
        _active_processing += 1
    try:
        yield
    finally:
        with _processing_lock:
            _active_processing -= 1


def _run_worker(directory: Path, policy: dict, runtime: dict, content_type: str) -> tuple[int, int]:
    # The decoder starts without the application's database or environment secrets.
    environment = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    timeout = runtime["process_timeout_seconds"]
    payload = json.dumps({
        "policy": policy,
        "content_type": content_type,
        "memory_bytes": runtime["process_memory_bytes"],
        "timeout_seconds": timeout,
    }).encode("utf-8")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(_WORKER), str(directory)],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImageProcessingUnavailableError("O processamento excedeu o tempo permitido.") from exc
    if result.returncode:
        logger.warning("Processador de imagens terminou com código %s.", result.returncode)
        raise ImageProcessingUnavailableError("Não foi possível concluir o processamento da imagem.")

    try:
        response = json.loads(result.stdout)
        if "error" in response:
            raise ImageProcessingError(response["error"])
        width, height = response["size"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ImageProcessingUnavailableError("Não foi possível concluir o processamento da imagem.") from exc
    return width, height


def process_vehicle_image(uploaded_file: UploadedFile) -> ProcessedImage:
    """Produce two metadata-free JPEGs, without retaining the source file."""
    policy = settings.VEHICLE_IMAGE_POLICY
    runtime = settings.VEHICLE_IMAGE_RUNTIME
    declared_type = (uploaded_file.content_type or "").lower().strip()
    with _processing_slot(runtime["max_concurrent_processing"]):
        try:
            with TemporaryDirectory(prefix="vehicle-image-") as temporary_directory:
                directory = Path(temporary_directory)
                with (directory / "source").open("wb") as destination:
                    input_digest = _read_upload(uploaded_file, policy["max_upload_bytes"], destination)
                width, height = _run_worker(directory, policy, runtime, declared_type)
                master = (directory / "master.jpg").read_bytes()
                thumbnail = (directory / "thumbnail.jpg").read_bytes()
        except OSError as exc:
            raise ImageProcessingUnavailableError("Não foi possível concluir o processamento da imagem.") from exc

    return ProcessedImage(
        master=master,
        thumbnail=thumbnail,
        width=width,
        height=height,
        byte_size=len(master) + len(thumbnail),
        sha256=sha256(master).hexdigest(),
        input_sha256=input_digest,
    )
