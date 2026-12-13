"""What is actually on the iPod: a read-only scan of the device volume. Qt-free."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from podbridge.core.tasks import CancelToken
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.scanner import AUDIO_EXTENSIONS, scan_paths

# Top-level folders that never hold music the user cares about (hidden folders such as .rockbox are skipped anyway).
EXCLUDED_TOP = frozenset({"playlists", "recordings", "calendars", "contacts", "notes", "video", "videos", "movies", "photos",
                          "system volume information", "$recycle.bin", "lost+found"})


@dataclass(frozen=True)
class DeviceTrack:
    rel: str  # POSIX path relative to the device root
    title: str | None
    artist: str | None
    album: str | None
    track_no: int | None
    duration_s: float | None
    codec: str | None
    size: int

    @property
    def display_title(self) -> str:
        return self.title or self.rel.rpartition("/")[2]


def music_roots(device: DeviceInfo) -> list[Path]:
    try:
        entries = sorted(os.scandir(device.mount_point), key=lambda e: e.name.lower())
    except OSError:
        return []
    return [Path(e.path) for e in entries
            if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name.lower() not in EXCLUDED_TOP]


def scan_device_library(device: DeviceInfo, cancel: CancelToken | None = None,
                        progress: Callable[[int], None] | None = None) -> list[DeviceTrack]:
    """Read tags of every audio file on the device. Never writes anything."""
    roots = music_roots(device)
    result = scan_paths(roots, cancel=cancel, progress=(lambda n, _f: progress(n)) if progress else None) if roots else None
    if result is None:
        return []
    tracks = []
    for t in result.tracks:
        try:
            rel = t.path.relative_to(device.mount_point).as_posix()
        except ValueError:
            continue
        tracks.append(DeviceTrack(rel, t.title, t.artist, t.album, t.track_no, t.duration_s, t.codec, t.size))
    # Files whose tags could not be read (damaged headers etc.) are still on the iPod: list them by name,
    # with artist/album taken from the Artist/Album/file folder layout when it looks like that.
    for err in result.errors:
        path = err.path
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        try:
            rel = path.relative_to(device.mount_point)
            size = path.stat().st_size
        except (ValueError, OSError):
            continue
        parts = rel.parts
        artist, album = (parts[-3], parts[-2]) if len(parts) >= 4 else (None, parts[-2] if len(parts) >= 3 else None)
        tracks.append(DeviceTrack(rel.as_posix(), None, artist, album, None, None, path.suffix.lstrip(".").lower(), size))
    tracks.sort(key=lambda x: ((x.artist or "").casefold(), (x.album or "").casefold(), x.track_no or 0, x.rel.casefold()))
    return tracks
