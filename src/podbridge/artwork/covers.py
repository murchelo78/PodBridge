"""Find album art and prepare it for the iPod's PortalPlayer CPU.

Progressive JPEGs can freeze/crash PP502x-based iPods, so output is always baseline, RGB.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path

import mutagen
from PIL import Image, ImageOps

log = logging.getLogger(__name__)
COVER_SIZE = 300


def extract_embedded_cover(path: Path) -> bytes | None:
    try:
        audio = mutagen.File(path)
    except Exception:
        return None
    if audio is None:
        return None
    try:
        pictures = getattr(audio, "pictures", None)
        if pictures:
            return bytes(pictures[0].data)
        tags = audio.tags
        if tags is None:
            return None
        for key in list(tags.keys()):
            if str(key).startswith("APIC"):
                return bytes(tags[key].data)
        if "covr" in tags and tags["covr"]:
            return bytes(tags["covr"][0])
    except Exception:
        log.debug("cover extraction failed for %s", path, exc_info=True)
    return None


def find_cover_bytes(track_path: Path, folder_artwork: Path | None) -> bytes | None:
    """Priority: embedded tag art, then cover.jpg/folder.jpg/... in the folder."""
    data = extract_embedded_cover(track_path)
    if data:
        return data
    if folder_artwork is not None:
        try:
            return folder_artwork.read_bytes()
        except OSError:
            return None
    return None


def prepare_cover_jpeg(data: bytes, size: int = COVER_SIZE) -> bytes:
    """Centre-crop to a square, resize to ``size``², return baseline optimised RGB JPEG."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                background = Image.new("RGB", img.size, (255, 255, 255))
                background.paste(img, mask=img.getchannel("A"))
                img = background
            else:
                img = img.convert("RGB")
        img = ImageOps.fit(img, (size, size), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=88, progressive=False, optimize=True)
        return out.getvalue()


def is_baseline_jpeg(data: bytes) -> bool:
    """True if the JPEG has no progressive (SOF2) frame."""
    with Image.open(io.BytesIO(data)) as img:
        return img.format == "JPEG" and not img.info.get("progressive") and not img.info.get("progression")
