"""Safe product-photo handling: validate, resize and store uploads as JPEG in UPLOAD_DIR."""
from pathlib import Path
from uuid import uuid4
from io import BytesIO
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError
from flask import current_app
from .common import DomainError

Image.MAX_IMAGE_PIXELS = 16_000_000


def save_image(upload):
    """Validate an uploaded photo (<=5 MB, JPEG/PNG/WebP, <=16 MP), fix rotation, shrink to 1200 px and save. Returns the file key."""
    data = upload.read(5*1024*1024+1)
    if len(data) > 5*1024*1024:
        raise DomainError("Photo must be no larger than 5 MB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as source:
                if source.format not in ("JPEG", "PNG", "WEBP"):
                    raise DomainError("Choose a JPEG, PNG or WebP photo.")
                if source.width*source.height > 16_000_000:
                    raise DomainError("Photo exceeds the 16 megapixel limit.")
                source.load()
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((1200, 1200))
                key = uuid4().hex+".jpg"
                image.save(Path(current_app.config["UPLOAD_DIR"])/key, "JPEG", quality=85)
                return key
    except (UnidentifiedImageError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise DomainError("The uploaded file is not a safe, valid image.") from exc


def remove_image(key):
    """Delete a stored photo by key (only well-formed keys, so no path tricks)."""
    if key and key.endswith(".jpg") and len(key) == 36:
        (Path(current_app.config["UPLOAD_DIR"])/key).unlink(missing_ok=True)
