"""Read-only health checks of an iPod. Qt-free: findings carry a code and parameters, the UI turns them into text."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.core.tasks import CancelToken
from podbridge.device_manager.cleanup import find_duplicates
from podbridge.device_manager.library import DeviceTrack, music_roots
from podbridge.device_manager.models import DeviceInfo
from podbridge.playlists.device_playlists import list_playlists, read_playlist
from podbridge.rockbox.info import read_config

MAX_PATH = 240  # Rockbox's path limit is around 260 characters including the mount point


@dataclass
class Finding:
    severity: str  # ok | info | warn | error
    code: str
    params: dict[str, object] = field(default_factory=dict)


def run_checks(device: DeviceInfo, tracks: list[DeviceTrack] | None, cancel: CancelToken | None = None) -> list[Finding]:
    out: list[Finding] = []
    add = lambda sev, code, **p: out.append(Finding(sev, code, p))  # noqa: E731

    def step() -> None:
        if cancel:
            cancel.raise_if_cancelled()

    # --- storage and filesystem
    if device.capacity_bytes and device.free_bytes is not None:
        pct = device.free_bytes * 100 / device.capacity_bytes
        if pct < 1:
            add("error", "space_critical", percent=f"{pct:.1f}")
        elif pct < 5:
            add("warn", "space_low", percent=f"{pct:.1f}")
        else:
            add("ok", "space_ok", percent=f"{pct:.0f}")
    fs = (device.filesystem or "").upper()
    if fs:
        if device.rockbox.installed and fs not in ("FAT32", "FAT", "FAT16", "VFAT"):
            add("warn", "fs_rockbox", fs=device.filesystem)
        else:
            add("ok", "fs_ok", fs=device.filesystem)
    step()

    # --- Rockbox installation
    rb = device.mount_point / ".rockbox"
    if device.rockbox.installed:
        add("ok", "rockbox_ok", version=device.rockbox.version or "?")
        cfg = read_config(rb / "config.cfg")
        if not (rb / "config.cfg").is_file():
            add("info", "no_config")
        elif "replaygain type" not in cfg:
            add("info", "replaygain_off")
        if not list(rb.glob("database_*.tcd")):
            add("warn", "no_database")
    elif device.apple.ipod_control_present:
        add("info", "apple_only")
    step()

    # --- music files
    roots = music_roots(device)
    leftovers = []
    for root in [*roots, device.mount_point / "Playlists"]:
        try:
            for dirpath, _d, files in os.walk(root):
                step()
                leftovers.extend(Path(dirpath, f) for f in files if f.endswith(".part"))
        except OSError:
            continue
    if leftovers:
        add("warn", "leftover_parts", count=len(leftovers), example=leftovers[0].name)
    else:
        add("ok", "no_leftovers")

    if tracks is None:
        add("info", "not_scanned")
    else:
        zero = [t for t in tracks if t.size == 0]
        if zero:
            add("error", "empty_files", count=len(zero), example=zero[0].rel)
        unreadable = [t for t in tracks if t.codec is None and t.size > 0]
        if unreadable:
            add("warn", "unreadable", count=len(unreadable), example=unreadable[0].rel)
        untagged = [t for t in tracks if not t.artist or not t.album]
        if untagged:
            add("info", "untagged", count=len(untagged))
        long_paths = [t for t in tracks if len(t.rel) > MAX_PATH]
        if long_paths:
            add("warn", "long_paths", count=len(long_paths), example=long_paths[0].rel)
        dupes = find_duplicates(tracks, device.mount_point)
        if dupes:
            add("warn", "duplicates", count=sum(len(g.extras) for g in dupes), groups=len(dupes))
        from podbridge.artwork import smart
        missing = smart.find_missing(device, tracks)
        if missing:
            add("info", "no_covers", count=len(missing))
        if not (zero or unreadable or long_paths or dupes):
            add("ok", "files_ok", count=len(tracks))
        # Rockbox database older than the newest music file -> new files are not in the database yet
        dbs = list(rb.glob("database_*.tcd")) if rb.is_dir() else []
        if dbs and tracks:
            try:
                db_time = max(p.stat().st_mtime for p in dbs)
                newest = 0.0
                for t in tracks:
                    step()
                    try:
                        newest = max(newest, (device.mount_point / t.rel).stat().st_mtime)
                    except OSError:
                        pass
                if newest > db_time + 60:
                    add("warn", "database_stale")
                else:
                    add("ok", "database_fresh")
            except OSError:
                pass

    # --- playlists
    broken = []
    for pl in list_playlists(device):
        step()
        try:
            gone = [i for i in read_playlist(device, pl) if not i.exists]
        except OSError:
            continue
        if gone:
            broken.append((pl.name, len(gone)))
    if broken:
        add("warn", "playlists_broken", count=len(broken), example=f"{broken[0][0]} ({broken[0][1]})")
    elif list_playlists(device):
        add("ok", "playlists_ok")
    return out
