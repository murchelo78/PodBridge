"""Smart Artwork for Rockbox iPods: give every album folder a ``cover.jpg`` it can show.

Order of sources: the picture embedded in one of the album's files (offline), then - only when the user
allows it - the Cover Art Archive. Covers are prepared as 300x300 baseline JPEG (progressive JPEGs can freeze
PortalPlayer iPods). Existing files are never overwritten. Qt-free.
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from podbridge.artwork.covers import extract_embedded_cover, prepare_cover_jpeg
from podbridge.core.tasks import CancelToken
from podbridge.device_manager.albums import album_artist, album_dir, find_cover
from podbridge.device_manager.library import DeviceTrack
from podbridge.device_manager.models import DeviceInfo
from podbridge.metadata.musicbrainz import LookupError_, MusicBrainz

log = logging.getLogger(__name__)
COVER_FILE = "cover.jpg"


@dataclass
class AlbumNeed:
    folder: str  # POSIX path relative to the iPod root
    album: str
    artist: str
    tracks: list[DeviceTrack]
    data: bytes | None = None  # prepared JPEG, once found
    source: str = ""  # "tags" | "online" | "file"
    error: str = ""
    searched: bool = False


def find_missing(device: DeviceInfo, tracks: list[DeviceTrack]) -> list[AlbumNeed]:
    """Album folders on the iPod that have no cover picture file."""
    by_folder: dict[str, list[DeviceTrack]] = defaultdict(list)
    for t in tracks:
        by_folder[album_dir(t.rel)].append(t)
    needs = []
    for folder, items in by_folder.items():
        if find_cover(device.mount_point, items[0].rel) is not None:
            continue
        album = next((t.album for t in items if t.album), None) or folder.rpartition("/")[2]
        needs.append(AlbumNeed(folder, album, album_artist(items) or next((t.artist for t in items if t.artist), "") or "",
                               items))
    needs.sort(key=lambda n: (n.album.casefold(), n.artist.casefold()))
    return needs


def cover_from_tags(device: DeviceInfo, need: AlbumNeed, max_files: int = 3) -> bytes | None:
    for t in need.tracks[:max_files]:
        raw = extract_embedded_cover(device.mount_point / t.rel)
        if raw:
            try:
                return prepare_cover_jpeg(raw)
            except Exception:  # noqa: BLE001 - unreadable picture: try the next file
                continue
    return None


def cover_online(mb: MusicBrainz, need: AlbumNeed, tries: int = 3) -> bytes | None:
    """Raises LookupError_ on network trouble. Sends only artist and album name."""
    for rid, _rank in mb.search_releases(need.album, need.artist or None)[:tries]:
        raw = mb.front_cover(rid)
        if raw:
            return prepare_cover_jpeg(raw)
    return None


def find_covers(device: DeviceInfo, needs: list[AlbumNeed], cancel: CancelToken, online: bool,
                mb: MusicBrainz | None = None, progress: Callable[[int, int], None] | None = None) -> None:
    """Fill ``data``/``source``/``error`` of each need in place."""
    for i, need in enumerate(needs):
        cancel.raise_if_cancelled()
        if progress:
            progress(i, len(needs))
        need.searched = True
        need.data = cover_from_tags(device, need)
        if need.data:
            need.source = "tags"
        elif online and mb is not None:
            try:
                need.data = cover_online(mb, need)
                need.source = "online" if need.data else ""
            except LookupError_ as exc:
                need.error = str(exc)
                break  # network down / blocked: stop instead of hammering the server
        if progress:
            progress(i + 1, len(needs))


def write_cover(device: DeviceInfo, folder: str, data: bytes) -> Path:
    """Write <folder>/cover.jpg on the iPod (atomic, verified size, never overwrites)."""
    root = device.mount_point.resolve()
    target = (root / folder / COVER_FILE).resolve()
    target.relative_to(root)  # must stay on the device
    if target.exists():
        raise FileExistsError(str(target))
    tmp = target.with_name(f".podbridge-{os.getpid()}-{COVER_FILE}.part")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if tmp.stat().st_size != len(data):
            raise OSError("size mismatch after writing the cover")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def save_covers(device: DeviceInfo, needs: list[AlbumNeed]) -> tuple[int, list[str]]:
    saved, errors = 0, []
    for n in needs:
        if not n.data:
            continue
        try:
            write_cover(device, n.folder, n.data)
            saved += 1
        except (OSError, ValueError) as exc:
            errors.append(f"{n.folder}: {exc}")
    return saved, errors
