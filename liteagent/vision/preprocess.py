"""Image preprocessing: strict PNG/JPEG/WEBP validation, 10 MB cap, EXIF strip, 1280px cap."""

from __future__ import annotations

import base64
import io

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_DIM = 1280
ALLOWED_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})


def preprocess_image(
    raw_bytes: bytes,
    *,
    max_dim: int = MAX_IMAGE_DIM,
    max_bytes: int = MAX_IMAGE_BYTES,
) -> tuple[bytes, str]:
    """Validate format & size <= 10 MB, strip EXIF metadata, and downscale to <= 1280px."""
    if not raw_bytes:
        raise ValueError("Image payload is empty.")
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Image exceeds {max_bytes // (1024 * 1024)} MB limit.")

    try:
        opened = Image.open(io.BytesIO(raw_bytes))
    except UnidentifiedImageError as exc:
        raise ValueError("Unsupported or invalid image payload.") from exc

    with opened:
        fmt = (opened.format or "").upper()
        if fmt not in ALLOWED_FORMATS:
            raise ValueError(f"Unsupported image format '{fmt}'. Allowed: PNG, JPEG, WEBP.")

        oriented = ImageOps.exif_transpose(opened)
        rgb = oriented.convert("RGB")

        width, height = rgb.size
        if max(width, height) > max_dim:
            rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        # Reconstruct pixel-only image via tobytes() (zero EXIF/info, zero Pillow 14 deprecation)
        clean = Image.frombytes("RGB", rgb.size, rgb.tobytes())

        out = io.BytesIO()
        clean.save(out, format="JPEG", quality=88, optimize=True)
        return out.getvalue(), "image/jpeg"


def preprocess_base64_image(b64_payload: str) -> tuple[bytes, str]:
    """Decode base64 (or data-URI) image and apply EXIF stripping + downscale."""
    raw_b64 = b64_payload.split(",", 1)[1] if "," in b64_payload else b64_payload
    try:
        decoded = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid base64 image payload: {exc}") from exc
    return preprocess_image(decoded)
