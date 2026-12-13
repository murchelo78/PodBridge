"""Read, create and edit .m3u8 playlists in /Playlists on the iPod. Qt-free."""

from __future__ import annotations

import os
import posixpath
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo
from podbridge.playlists.m3u import PlaylistEntry, build_m3u8
from podbridge.transfer_queue.paths import sanitize_component

PLAYLIST_DIR = "Playlists"


@dataclass(frozen=True)
class PlaylistFile:
    name: str  # without extension
    path: Path
    rel: str  # POSIX path relative to the device root


@dataclass(frozen=True)
class PlaylistItem:
    rel: str  # track path relative to the device root
    title: str | None
    exists: bool


def playlist_dir(device: DeviceInfo) -> Path:
    return device.mount_point / PLAYLIST_DIR


def list_playlists(device: DeviceInfo) -> list[PlaylistFile]:
    folder = playlist_dir(device)
    if not folder.is_dir():
        return []
    return [PlaylistFile(p.stem, p, f"{PLAYLIST_DIR}/{p.name}")
            for p in sorted(folder.glob("*.m3u8"), key=lambda p: p.name.casefold()) if not p.name.startswith(".")]


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1250"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def read_playlist(device: DeviceInfo, playlist: PlaylistFile) -> list[PlaylistItem]:
    items: list[PlaylistItem] = []
    title: str | None = None
    base = posixpath.dirname(playlist.rel)
    for raw in _decode(playlist.path.read_bytes()).splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.upper().startswith("#EXTINF:") and "," in line:
                title = line.partition(",")[2].strip() or None
            continue
        line = line.replace("\\", "/")
        rel = posixpath.normpath(line.lstrip("/") if line.startswith("/") else posixpath.join(base, line))
        if rel.startswith(".."):
            title = None
            continue  # points outside the device: ignored
        items.append(PlaylistItem(rel, title, (device.mount_point / rel).is_file()))
        title = None
    return items


def _target(device: DeviceInfo, name: str) -> Path:
    return playlist_dir(device) / f"{sanitize_component(name, 'Playlist')}.m3u8"


def write_playlist(device: DeviceInfo, name: str, entries: list[PlaylistEntry], backup_dir: Path | None = None,
                   *, replace: bool = False) -> PlaylistFile:
    """Atomically write a playlist. An existing file is replaced only when ``replace`` is true (an edit the user
    asked for), and then a copy of the old file is kept in ``backup_dir``."""
    target = _target(device, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not replace:
            raise FileExistsError(target.name)
        if backup_dir is not None:
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{target.name}")
    rel = f"{PLAYLIST_DIR}/{target.name}"
    tmp = target.with_name(f".podbridge-{os.getpid()}-{target.name}.part")
    tmp.write_bytes(build_m3u8(entries, rel))
    with tmp.open("r+b") as handle:
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return PlaylistFile(target.stem, target, rel)


def delete_playlist(playlist: PlaylistFile, backup_dir: Path | None = None) -> None:
    """Remove a playlist file (a copy goes to ``backup_dir`` first). Music files are never touched."""
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(playlist.path, backup_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{playlist.path.name}")
    playlist.path.unlink()


def entries_for(items: list[PlaylistItem], index: dict[str, "object"]) -> list[PlaylistEntry]:
    """Turn playlist items into entries, using tags from a device scan (``index``: rel -> DeviceTrack) when known."""
    out = []
    for it in items:
        t = index.get(it.rel)
        if t is not None:
            out.append(PlaylistEntry(it.rel, getattr(t, "title", None) or it.title, getattr(t, "artist", None),
                                     getattr(t, "duration_s", None)))
        else:
            out.append(PlaylistEntry(it.rel, it.title))
    return out


def append_tracks(device: DeviceInfo, name: str, tracks: list, backup_dir: Path | None = None) -> tuple[PlaylistFile, int]:
    """Add tracks (DeviceTrack objects) to a playlist, creating it if needed. Skips tracks already in it."""
    target = _target(device, name)
    existing = PlaylistFile(target.stem, target, f"{PLAYLIST_DIR}/{target.name}")
    items = read_playlist(device, existing) if target.exists() else []
    have = {i.rel for i in items}
    entries = [PlaylistEntry(i.rel, i.title) for i in items]
    added = 0
    for t in tracks:
        if t.rel not in have:
            entries.append(PlaylistEntry(t.rel, t.title, t.artist, t.duration_s))
            have.add(t.rel)
            added += 1
    return write_playlist(device, name, entries, backup_dir, replace=target.exists()), added


def rewrite_playlists(device: DeviceInfo, mapping: dict[str, str], backup_dir: Path | None) -> int:
    """Point playlist lines at new locations (``mapping``: old rel -> new rel). Returns how many playlists changed.

    A line that gets redirected to a track the playlist already lists is dropped (with its #EXTINF), so two copies
    of one song merged into one do not appear twice. A copy of each changed playlist goes to ``backup_dir`` first.
    """
    folded = {k.casefold(): v for k, v in mapping.items()}
    changed = 0
    for pl in list_playlists(device):
        raw = pl.path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        base = posixpath.dirname(pl.rel)
        out: list[str] = []
        pending: list[str] = []  # #EXTINF lines waiting for their path line
        seen: set[str] = set()
        redirected: set[str] = set()
        touched = False
        for line in _decode(raw).splitlines(keepends=True):
            body = line.rstrip("\r\n")
            ending = line[len(body):]
            text = body.strip()
            if not text:
                out.append(line)
                continue
            if text.startswith("#"):
                (pending if text.upper().startswith("#EXTINF:") else out).append(line)
                continue
            back = "\\" in text
            norm = text.replace("\\", "/")
            absolute = norm.startswith("/")
            rel = posixpath.normpath(norm.lstrip("/") if absolute else posixpath.join(base, norm))
            new = folded.get(rel.casefold())
            if new:
                if new.casefold() in seen:  # already listed: drop this line and its #EXTINF
                    pending.clear()
                    touched = True
                    continue
                rel = new
                redirected.add(new.casefold())
                value = "/" + new if absolute else posixpath.relpath(new, base)
                body = value.replace("/", "\\") if back else value
                touched = True
            elif rel.casefold() in redirected:  # the surviving copy was listed after a redirected one
                pending.clear()
                touched = True
                continue
            seen.add(rel.casefold())
            out.extend(pending)
            pending.clear()
            out.append(body + ending)
        out.extend(pending)
        if not touched:
            continue
        if backup_dir is not None:
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pl.path, backup_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{pl.path.name}")
        tmp = pl.path.with_name(f".podbridge-{os.getpid()}-{pl.path.name}.part")
        tmp.write_bytes((b"\xef\xbb\xbf" if bom else b"") + "".join(out).encode("utf-8"))
        with tmp.open("r+b") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, pl.path)
        changed += 1
    return changed


def repair_missing(device: DeviceInfo, tracks: list, backup_dir: Path | None) -> tuple[int, int]:
    """Redirect playlist entries whose file is gone to the same song elsewhere on the iPod.

    A replacement is a file with the same song name once the track number, punctuation (apostrophes, '?'
    turned into '_' ...) and letter case are ignored. With several candidates the one in the folder where the
    playlist's other songs live wins, otherwise the newest. Falls back to the #EXTINF title.
    Returns (entries redirected, entries still missing). Nothing is deleted from the playlists.
    """
    import re
    from collections import Counter

    from podbridge.device_manager.cleanup import _title_key

    def name_key(rel: str) -> str:
        stem = posixpath.splitext(posixpath.basename(rel))[0]
        return _norm_title(re.sub(r"^\s*\d+\s*[-.)]?\s*", "", stem))

    by_name: dict[str, list] = {}
    by_title: dict[str, list] = {}
    for t in tracks:
        by_name.setdefault(name_key(t.rel), []).append(t)
        by_title.setdefault(_title_key(t), []).append(t)

    def mtime(t) -> float:
        try:
            return (device.mount_point / t.rel).stat().st_mtime
        except OSError:
            return 0.0

    mapping: dict[str, str] = {}
    left = 0
    for pl in list_playlists(device):
        try:
            items = read_playlist(device, pl)
        except OSError:
            continue
        homes = Counter(posixpath.dirname(i.rel) for i in items if i.exists)
        for it in items:
            if it.exists or it.rel in mapping:
                continue
            cands = by_name.get(name_key(it.rel)) or []
            if not cands and it.title:
                cands = by_title.get(_norm_title(it.title), [])
            if cands:
                best = max(cands, key=lambda t: (homes.get(posixpath.dirname(t.rel), 0), mtime(t)))
                mapping[it.rel] = best.rel
            else:
                left += 1
    if mapping:
        rewrite_playlists(device, mapping, backup_dir)
    return len(mapping), left


def _norm_title(text: str) -> str:
    import re
    return re.sub(r"[\W_]+", "", text.casefold())
