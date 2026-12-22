import io
import os
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
# Guard against decompression bombs (~20 MP max)
Image.MAX_IMAGE_PIXELS = 20_000_000

# Deterministic initials palette: every (bg, fg) pair verified >= 4.5:1 WCAG contrast
INITIALS_PALETTE = [
    ("#7A4A2B", "#FFFFFF"),  # 7.39:1
    ("#2F7D5B", "#FFFFFF"),  # 4.99:1
    ("#1F6662", "#FFFFFF"),  # 6.72:1
    ("#9A3412", "#FFFFFF"),  # 6.89:1
    ("#374151", "#FFFFFF"),  # 10.31:1
    ("#F2B33D", "#2B1A10"),  # 8.98:1
    ("#E2672B", "#2B1A10"),  # 4.94:1
    ("#5B21B6", "#FFFFFF"),  # 8.85:1
]


def initials_colors_for(seed_id: int) -> tuple[str, str]:
    return INITIALS_PALETTE[abs(int(seed_id or 0)) % len(INITIALS_PALETTE)]


def _center_crop_square(img: Image.Image) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def process_and_save_square_image(uploaded_file, subdir: str) -> tuple[str, str]:
    """
    Validate, strip EXIF/GPS metadata, center-crop square, resize to 256x256 and 96x96,
    re-encode as WebP under random UUID filenames in MEDIA_ROOT/<subdir>/.
    Returns (rel_path_256, rel_path_96).
    """
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ValidationError("Image must be 5 MB or smaller.")

    raw = uploaded_file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValidationError("Image must be 5 MB or smaller.")

    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise ValidationError("Only JPEG, PNG, and WebP images are allowed.")
            probe.verify()
    except ValidationError:
        raise
    except Image.DecompressionBombError:
        raise ValidationError("Image dimensions are too large.")
    except Exception:
        raise ValidationError("Invalid or corrupted image file.")

    try:
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            square = _center_crop_square(img)
            img_256 = square.resize((256, 256), Image.Resampling.LANCZOS)
            img_96 = square.resize((96, 96), Image.Resampling.LANCZOS)
    except Image.DecompressionBombError:
        raise ValidationError("Image dimensions are too large.")
    except Exception:
        raise ValidationError("Could not process image file.")

    out_dir = Path(settings.MEDIA_ROOT) / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    rel_256 = f"{subdir}/{token}_256.webp"
    rel_96 = f"{subdir}/{token}_96.webp"

    # Re-encoding as fresh WebP without exif arg strips all metadata (EXIF, GPS, comments)
    img_256.save(Path(settings.MEDIA_ROOT) / rel_256, format="WEBP", quality=85, method=4)
    img_96.save(Path(settings.MEDIA_ROOT) / rel_96, format="WEBP", quality=85, method=4)
    return rel_256, rel_96


def delete_media_file(rel_path: str) -> None:
    if not rel_path:
        return
    try:
        full = Path(settings.MEDIA_ROOT) / rel_path
        if full.exists() and full.is_file():
            os.remove(full)
    except OSError:
        pass


def media_url_with_version(rel_path: str, version: int) -> str:
    if not rel_path:
        return ""
    base = settings.MEDIA_URL.rstrip("/")
    return f"{base}/{rel_path.lstrip('/')}?v={version}"
