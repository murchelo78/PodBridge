"""Group files on the iPod into albums. Qt-free (used by the Device library page and Smart Artwork)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from podbridge.device_manager.library import DeviceTrack

_COVER_NAMES = ("cover.jpg", "folder.jpg", "cover.png", "folder.png", "front.jpg", "album.jpg")


_DISC_DIR = re.compile(r"^(cd|disc|disk|dvd)\s*[-_ ]*\d+\b", re.IGNORECASE)


def album_dir(rel: str) -> str:
    """Folder that holds one album: the file's folder, or its parent when that is just 'CD 1' / 'Disc 2'."""
    parts = rel.split("/")[:-1]
    if len(parts) >= 3 and _DISC_DIR.match(parts[-1]):
        parts = parts[:-1]
    return "/".join(parts)


_CREDIT_SPLIT = re.compile(r"\s*(?:,|;|&|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b|\s[x×]\s)\s*", re.IGNORECASE)


def album_artist(items: list[DeviceTrack]) -> str | None:
    """The artist an album belongs to (like iTunes' "Album Artist").

    Every track's artist tag counts both as a whole ("Simon & Garfunkel") and split into credited names
    ("Mata", "Roxie"). The name credited on more than half of the tracks wins, a whole tag winning ties.
    None when nobody does (a compilation)."""
    counts: Counter[str] = Counter()
    shown: dict[str, str] = {}
    whole: set[str] = set()
    for t in items:
        if not t.artist:
            continue
        names = {t.artist.strip()} | {n.strip() for n in _CREDIT_SPLIT.split(t.artist) if n.strip()}
        for n in names:
            counts[n.casefold()] += 1
            shown.setdefault(n.casefold(), n)
        whole.add(t.artist.strip().casefold())
    if not counts:
        return None
    best = max(counts.items(), key=lambda kv: (kv[1], kv[0] in whole, -len(kv[0])))
    return shown[best[0]] if best[1] > 0.5 * len(items) else None


def find_cover(mount: Path, rel: str) -> Path | None:
    folder = (mount / rel).parent
    for d in (folder, folder.parent):
        if d == mount or not str(d).startswith(str(mount)):
            continue
        for name in _COVER_NAMES:
            f = d / name
            if f.is_file():
                return f
    return None
