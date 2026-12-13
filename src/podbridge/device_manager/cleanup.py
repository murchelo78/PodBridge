"""Find and remove duplicate files on the iPod. Qt-free.

Deleting is the only write this module does, only on files the caller names explicitly (after the user confirmed),
only audio files / cover images inside the device's music folders.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from podbridge.database.db import Database
from podbridge.device_manager.library import DeviceTrack, music_roots
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.scanner import AUDIO_EXTENSIONS

DURATION_TOLERANCE_S = 2.0
_COVER_NAMES = {"cover.jpg", "cover.png", "folder.jpg", "folder.png"}


def _norm(text: str | None) -> str:
    return re.sub(r"[\W_]+", "", (text or "").casefold())


def _title_key(t: DeviceTrack) -> str:
    if t.title:
        return _norm(t.title)
    stem = Path(t.rel).stem
    return _norm(re.sub(r"^\s*\d+\s*[-.)]?\s*", "", stem))


@dataclass
class DuplicateGroup:
    keep: DeviceTrack
    extras: list[DeviceTrack]


def find_duplicates(tracks: list[DeviceTrack], mount: Path) -> list[DuplicateGroup]:
    """Same title (+ artist when both known) and nearly the same length = same recording.

    The copy to keep is the newest file (that is the one PodBridge wrote last, with the corrected tags)."""
    by_title: dict[str, list[DeviceTrack]] = {}
    for t in tracks:
        key = _title_key(t)
        if key:
            by_title.setdefault(key, []).append(t)

    def mtime(t: DeviceTrack) -> float:
        try:
            return (mount / t.rel).stat().st_mtime
        except OSError:
            return 0.0

    groups: list[DuplicateGroup] = []
    for items in by_title.values():
        if len(items) < 2:
            continue
        items = sorted(items, key=lambda t: t.duration_s or 0)
        cluster: list[DeviceTrack] = []
        clusters = []
        for t in items:
            if cluster and (t.duration_s or 0) - (cluster[-1].duration_s or 0) > DURATION_TOLERANCE_S:
                clusters.append(cluster)
                cluster = []
            cluster.append(t)
        clusters.append(cluster)
        for c in clusters:
            # split by artist when both sides know it
            subs: list[list[DeviceTrack]] = []
            for t in c:
                for sub in subs:
                    ref = sub[0]
                    if not (_norm(ref.artist) and _norm(t.artist)) or _norm(ref.artist) == _norm(t.artist):
                        sub.append(t)
                        break
                else:
                    subs.append([t])
            for sub in subs:
                if len(sub) > 1:
                    ordered = sorted(sub, key=lambda t: (-mtime(t), len(t.rel), t.rel))
                    groups.append(DuplicateGroup(ordered[0], ordered[1:]))
    groups.sort(key=lambda g: g.keep.rel.lower())
    return groups


def delete_files(device: DeviceInfo, rels: list[str], db: Database | None = None,
                 redirect: dict[str, str] | None = None, backup_dir: Path | None = None) -> tuple[int, list[str]]:
    """Delete the named audio files; then remove folders left empty (a lone cover image goes with its folder).

    ``redirect`` (deleted rel -> surviving copy) makes playlists that listed a deleted file point at the copy."""
    root = device.mount_point.resolve()
    allowed = [r.resolve() for r in music_roots(device)]
    deleted, errors, parents = 0, [], set()
    removed: list[str] = []
    for rel in rels:
        try:
            path = (root / rel)
            if path.is_symlink() or path.suffix.lower() not in AUDIO_EXTENSIONS:
                raise ValueError("not an audio file")
            real = path.resolve()
            if not any(real.is_relative_to(a) for a in allowed):
                raise ValueError("outside the music folders")
            real.unlink()
            deleted += 1
            removed.append(rel)
            parents.add(real.parent)
            if db is not None:
                with db.transaction() as conn:
                    conn.execute("DELETE FROM transfers WHERE device_uid=? AND dest_rel=?", (device.uid, rel))
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {exc}")
    for folder in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        _prune(folder, root, allowed)
    if redirect:
        from podbridge.playlists.device_playlists import rewrite_playlists
        try:
            rewrite_playlists(device, {r: redirect[r] for r in removed if r in redirect}, backup_dir)
        except OSError as exc:
            errors.append(f"playlists: {exc}")
    return deleted, errors


def _prune(folder: Path, root: Path, allowed: list[Path]) -> None:
    while folder != root and any(folder.is_relative_to(a) and folder != a for a in allowed):
        try:
            left = [e for e in os.scandir(folder)]
        except OSError:
            return
        if any(not (e.is_file() and e.name.lower() in _COVER_NAMES) for e in left):
            return
        try:
            for e in left:
                os.unlink(e.path)
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent
