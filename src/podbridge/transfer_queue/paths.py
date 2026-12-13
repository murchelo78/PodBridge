"""FAT32/NTFS-safe path building for files written to an iPod."""

from __future__ import annotations

import re
import unicodedata

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}
MAX_COMPONENT = 120  # well below the 255 FAT32 long-name limit; keeps total paths short


def sanitize_component(name: str | None, fallback: str = "Unknown") -> str:
    text = unicodedata.normalize("NFC", (name or "").strip())
    text = _ILLEGAL.sub("_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    if text.split(".")[0].upper() in _RESERVED:
        text = "_" + text
    if len(text) > MAX_COMPONENT:
        text = text[:MAX_COMPONENT].rstrip(" .")
    return text


def track_filename(track_no: int | None, disc_no: int | None, disc_count: int,
                   title: str | None, ext: str) -> str:
    """'03 - Title.ext', or '2-03 - Title.ext' on multi-disc albums."""
    base = sanitize_component(title, "Track")
    number = f"{track_no:02d}" if track_no else ""
    if disc_count > 1 and disc_no:
        number = f"{disc_no}-{number or '00'}"
    stem = f"{number} - {base}" if number else base
    ext = ext if ext.startswith(".") else "." + ext
    room = MAX_COMPONENT - len(ext)
    return stem[:room].rstrip(" .") + ext.lower()
