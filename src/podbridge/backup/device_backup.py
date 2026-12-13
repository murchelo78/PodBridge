"""Silent, lightweight backup of critical iPod metadata (never music files)."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo

log = logging.getLogger(__name__)
KEEP_SNAPSHOTS = 10
MAX_FILE_BYTES = 50 * 1024 * 1024


def _candidates(mount: Path) -> list[Path]:
    files: list[Path] = []
    for rel in ("iPod_Control/iTunes/iTunesDB", "iPod_Control/Artwork/ArtworkDB",
                "iPod_Control/iTunes/Play Counts", "iPod_Control/Device/SysInfo",
                "iPod_Control/Device/SysInfoExtended"):
        files.append(mount / rel)
    playlists = mount / "Playlists"
    if playlists.is_dir():
        files.extend(sorted(p for p in playlists.glob("*.m3u*") if not p.name.startswith(".")))
    rb = mount / ".rockbox"
    if rb.is_dir():
        files.extend(sorted(rb.glob("*.cfg")))
        eqs = rb / "eqs"
        if eqs.is_dir():
            files.extend(sorted(p for p in eqs.iterdir() if p.is_file()))
    return [p for p in files if p.is_file() and p.stat().st_size <= MAX_FILE_BYTES]


def _digest(files: list[tuple[str, Path]]) -> str:
    h = hashlib.sha256()
    for rel, path in files:
        h.update(rel.encode())
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def backup_device_metadata(device: DeviceInfo, backup_root: Path, force: bool = False) -> Path | None:
    """Copy metadata into ``backup_root/<uid>/<timestamp>/``. Returns the snapshot directory, or
    None when there was nothing to back up or (unless ``force``) nothing changed since the latest snapshot."""
    mount = device.mount_point
    files = [(p.relative_to(mount).as_posix(), p) for p in _candidates(mount)]
    if not files:
        return None
    safe_uid = device.uid.replace(":", "_")
    target_root = backup_root / safe_uid
    target_root.mkdir(parents=True, exist_ok=True)
    digest = _digest(files)
    snapshots = sorted(p for p in target_root.iterdir() if p.is_dir())
    if snapshots and not force and (snapshots[-1] / ".digest").read_text(encoding="utf-8", errors="ignore") == digest:
        return None
    snap = target_root / time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while snap.exists():
        n += 1
        snap = target_root / f"{time.strftime('%Y%m%d-%H%M%S')}-{n}"
    tmp = snap.with_name(snap.name + ".partial")
    for rel, path in files:
        dest = tmp / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    (tmp / ".digest").write_text(digest, encoding="utf-8")
    tmp.rename(snap)
    for old in sorted(p for p in target_root.iterdir() if p.is_dir() and not p.name.endswith(".partial"))[:-KEEP_SNAPSHOTS]:
        shutil.rmtree(old, ignore_errors=True)
    log.info("Backed up %d metadata files of %s to %s", len(files), device.name, snap)
    return snap


@dataclass(frozen=True)
class Snapshot:
    path: Path
    name: str
    taken: float  # file time of the snapshot folder
    files: tuple[tuple[str, int], ...]  # (path relative to the iPod root, size)

    @property
    def total_bytes(self) -> int:
        return sum(size for _rel, size in self.files)


def list_snapshots(device: DeviceInfo, backup_root: Path) -> list[Snapshot]:
    """Snapshots of this device, newest first."""
    folder = backup_root / device.uid.replace(":", "_")
    if not folder.is_dir():
        return []
    out = []
    for snap in sorted((p for p in folder.iterdir() if p.is_dir() and not p.name.endswith(".partial")), reverse=True):
        files = tuple(sorted((p.relative_to(snap).as_posix(), p.stat().st_size)
                             for p in snap.rglob("*") if p.is_file() and p.name != ".digest"))
        out.append(Snapshot(snap, snap.name, snap.stat().st_mtime, files))
    return out


def _check_restorable(rel: str, source: Path) -> None:
    size = source.stat().st_size
    if size == 0:
        raise ValueError("the backed-up file is empty")
    if rel.endswith("iTunesDB"):
        with source.open("rb") as fh:
            if fh.read(4) != b"mhbd":
                raise ValueError("not a valid iTunesDB")


def restore_files(device: DeviceInfo, snapshot: Snapshot, rels: list[str], backup_root: Path) -> tuple[int, list[str], Path | None]:
    """Put selected files of a snapshot back onto the iPod.

    First takes a fresh snapshot of the current state (so the restore itself can be undone), then replaces each
    file through a temporary name + atomic swap. Only files that the snapshot really contains are restored.
    Returns (restored, errors, safety snapshot).
    """
    safety = backup_device_metadata(device, backup_root, force=True)
    allowed = {rel for rel, _size in snapshot.files}
    root = device.mount_point.resolve()
    done, errors = 0, []
    for rel in rels:
        try:
            if rel not in allowed:
                raise ValueError("not part of this backup")
            source = (snapshot.path / rel).resolve()
            source.relative_to(snapshot.path.resolve())
            target = (root / rel).resolve()
            target.relative_to(root)
            _check_restorable(rel, source)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".podbridge-{os.getpid()}-{target.name}.part")
            try:
                shutil.copyfile(source, tmp)
                with tmp.open("r+b") as fh:
                    os.fsync(fh.fileno())
                if tmp.stat().st_size != source.stat().st_size:
                    raise OSError("size mismatch after copying")
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            done += 1
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {exc}")
    return done, errors, safety


def delete_snapshot(snapshot: Snapshot, backup_root: Path) -> None:
    """Remove one snapshot folder (only inside the backup folder)."""
    snapshot.path.resolve().relative_to(backup_root.resolve())
    shutil.rmtree(snapshot.path)
