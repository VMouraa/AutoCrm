"""Isolated Pillow worker. Receives only processing settings and a staging path."""

import ctypes
import json
import math
import os
import struct
import sys
import warnings
import zlib
from pathlib import Path

from PIL import Image, ImageFile, ImageOps


_MIME_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
_GENERIC_TYPES = {"", "application/octet-stream"}
_PNG_IEND_CHECKSUM = b"\xaeB`\x82"


class InvalidImage(Exception):
    pass


def _apply_windows_limits(memory_bytes: int, time_seconds: int):
    from ctypes import wintypes

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", ctypes.c_uint64 * 6),  # IO_COUNTERS
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimitInformation()
    # JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_PROCESS_TIME | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    limits.BasicLimitInformation.LimitFlags = 0x100 | 0x2 | 0x8
    limits.BasicLimitInformation.ActiveProcessLimit = 1
    limits.BasicLimitInformation.PerProcessUserTimeLimit = time_seconds * 10_000_000
    limits.ProcessMemoryLimit = memory_bytes
    # JobObjectExtendedLimitInformation = 9
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not (
        kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(job)
        raise error
    # Retain the job handle for the lifetime of this short-lived worker process.


def _apply_process_limits(memory_bytes: int, timeout_seconds: float):
    time_seconds = math.ceil(timeout_seconds)
    if os.name == "nt":
        _apply_windows_limits(memory_bytes, time_seconds)
        return

    import resource

    for limit, maximum in ((resource.RLIMIT_AS, memory_bytes), (resource.RLIMIT_CPU, time_seconds)):
        inherited = [value for value in resource.getrlimit(limit) if value != resource.RLIM_INFINITY]
        cap = min(maximum, *inherited) if inherited else maximum
        resource.setrlimit(limit, (cap, cap))


def _validate_header(image: Image.Image, policy: dict, declared_type: str, webp_animation: bool):
    if image.format not in policy["input_formats"]:
        raise InvalidImage("Envie uma imagem JPEG, PNG ou WebP estático válida.")
    width, height = image.size
    if min(width, height) < 1 or max(width, height) > policy["max_input_side"]:
        raise InvalidImage("As dimensões da imagem excedem os limites permitidos.")
    if width * height > policy["max_pixels"]:
        raise InvalidImage("A imagem excede o limite de pixels permitido.")
    frame_limit = min(1, policy["max_webp_frames"]) if image.format == "WEBP" else 1
    if (
        getattr(image, "n_frames", 1) > frame_limit
        or image.get_format_mimetype() == "image/apng"
        or webp_animation
    ):
        raise InvalidImage("Imagens animadas não são permitidas.")
    if declared_type not in _GENERIC_TYPES and declared_type != _MIME_TYPES[image.format]:
        raise InvalidImage("O tipo informado do arquivo não corresponde ao conteúdo da imagem.")


def _flatten_alpha(rgba: Image.Image) -> Image.Image:
    with rgba.getchannel("A") as mask:
        output = Image.new("RGB", rgba.size, "white")
        output.paste(rgba, mask=mask)
        return output


def _rgb(image: Image.Image) -> Image.Image:
    if image.mode == "I;16":
        # Direct RGB conversion clips 16-bit samples above 255 instead of rescaling them.
        transparent_sample = image.info.get("transparency")
        levels = [255 if sample == transparent_sample else (sample + 128) // 257 for sample in range(65536)]
        with image.convert("I") as samples, samples.point(levels, mode="L") as grayscale:
            return grayscale.convert("RGB")
    if image.mode == "RGBA":
        return _flatten_alpha(image)
    if image.has_transparency_data:
        with image.convert("RGBA") as rgba:
            return _flatten_alpha(rgba)
    return image.convert("RGB")


def _verify_image(path: Path, policy: dict, declared_type: str):
    # Keep the verification decoder scoped here so it is released before reopening.
    with path.open("rb") as stream:
        header = stream.read(21)
        # VP8X's animation flag also detects animated containers with only one frame.
        webp_animation = header[8:16] == b"WEBPVP8X" and len(header) == 21 and bool(header[20] & 0x02)
        with Image.open(stream, formats=policy["input_formats"]) as unverified:
            _validate_header(unverified, policy, declared_type, webp_animation)
            unverified.verify()
            # Pillow's PNG verification stops at IEND, before validating its checksum.
            if unverified.format == "PNG" and stream.read(5) != _PNG_IEND_CHECKSUM:
                raise InvalidImage("A imagem está corrompida ou incompleta.")


def _load_image(path: Path, policy: dict, declared_type: str) -> Image.Image:
    try:
        _verify_image(path, policy, declared_type)
        with Image.open(path, formats=policy["input_formats"]) as source:
            source.load()
            ImageOps.exif_transpose(source, in_place=True)
            return _rgb(source)
    except Image.UnidentifiedImageError as exc:
        raise InvalidImage("Envie uma imagem JPEG, PNG ou WebP estático válida.") from exc
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise InvalidImage("A imagem excede o limite de pixels permitido.") from exc
    except (OSError, EOFError, ValueError, SyntaxError, IndexError, OverflowError, struct.error, zlib.error) as exc:
        raise InvalidImage("A imagem está corrompida ou incompleta.") from exc


def _write_variants(directory: Path, policy: dict, declared_type: str) -> tuple[int, int]:
    Image.MAX_IMAGE_PIXELS = policy["max_pixels"]
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        output = _load_image(directory / "source", policy, declared_type)
    with output:
        output.info.clear()
        options = {"format": policy["output_format"], "quality": policy["jpeg_quality"]}
        master_side = policy["max_output_side"]
        output.thumbnail((master_side, master_side), Image.Resampling.LANCZOS)
        size = output.size
        output.save(directory / "master.jpg", **options)
        thumbnail_side = policy["max_thumbnail_side"]
        output.thumbnail((thumbnail_side, thumbnail_side), Image.Resampling.LANCZOS)
        output.save(directory / "thumbnail.jpg", **options)
        return size


def _main():
    directory = Path(sys.argv[1])
    request = json.load(sys.stdin)
    policy = request["policy"]
    _apply_process_limits(request["memory_bytes"], request["timeout_seconds"])
    try:
        result = {"size": _write_variants(directory, policy, request["content_type"])}
    except InvalidImage as exc:
        result = {"error": str(exc)}
    except MemoryError:
        result = {"error": "A imagem excede o limite de memória de processamento."}
    print(json.dumps(result))


if __name__ == "__main__":
    _main()
