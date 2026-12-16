"""Photos for an iPod running the original Apple firmware: <iPod>/Photos/Photo Database + Thumbs/F10xx_1.ithmb.

Every change follows the project rules for iPod databases: the old files are backed up first, the new ones are
built and re-read in memory, written through temp files, checked after writing, and everything is put back if a
step fails. Only the iPod Video (5th / 5.5th generation) formats are known; other models are refused.

Status: Experimental - never tried on a real iPod until the owner's test."""

from __future__ import annotations

import logging
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from podbridge.apple_firmware import photodb as pdb
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.repository import quick_fingerprint
from podbridge.photo_engine.rockbox_photos import PhotoReport

log = logging.getLogger(__name__)

DEST = "apple-photo"
SUPPORTED_PROFILES = frozenset({"ipod_video_5g", "ipod_video_5_5g"})
FREE_SPACE_BUFFER = 50 * 1024 * 1024


def photos_problem(device: DeviceInfo) -> str | None:
    """None when PodBridge may write photos for this iPod, else a short reason."""
    if device.profile is None or device.profile.key not in SUPPORTED_PROFILES:
        return "only the iPod Video (5th / 5.5th generation) photo format is known"
    if not (device.mount_point / "iPod_Control" / "iTunes").is_dir():
        return "this iPod has no Apple database"
    folder = device.mount_point / pdb.PHOTOS_DIR
    try:
        data, files = pdb.read_files(folder)
        if data is None:
            if files:
                return "the iPod has thumbnail files but no photo database"
        else:
            pdb.check_roundtrip(data)
    except (OSError, pdb.PhotoDBError) as exc:
        return str(exc) or type(exc).__name__
    return None


@dataclass(frozen=True)
class ApplePhoto:
    image_id: int
    name: str
    size: int  # size of the original picture


def list_apple_photos(device: DeviceInfo, db: Database | None = None) -> list[ApplePhoto]:
    """The pictures in the iPod's photo database (empty when it has none or cannot be read)."""
    try:
        data, _files = pdb.read_files(device.mount_point / pdb.PHOTOS_DIR)
        if data is None:
            return []
        parsed = pdb.parse(data)
    except (OSError, pdb.PhotoDBError):
        return []
    names: dict[int, str] = {}
    if db is not None:
        for r in db.conn.execute("SELECT dest_rel, source_path FROM transfers WHERE device_uid=? AND destination=?",
                                 (device.uid, DEST)):
            try:
                names[int(r["dest_rel"].partition(":")[2])] = Path(r["source_path"]).name
            except ValueError:
                pass
    return [ApplePhoto(p.image_id, names.get(p.image_id, f"#{p.image_id}"), p.orig_size) for p in parsed.photos]


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".podbridge-tmp")
    try:
        with tmp.open("wb") as w:
            w.write(data)
            w.flush()
            os.fsync(w.fileno())
        if tmp.read_bytes() != data:
            raise OSError(f"verification failed: {path.name} read back from the iPod differs")
        os.replace(tmp, path)
        if path.read_bytes() != data:
            raise OSError(f"verification failed after replacing {path.name}")
    finally:
        tmp.unlink(missing_ok=True)


def _write_set(folder: Path, db_bytes: bytes, ithmb: dict[int, bytes], backup_root: Path,
               before_db: bytes | None, before_files: dict[int, bytes]) -> Path:
    """Back up what exists, write thumbnails then the database, restore everything if any step fails."""
    backup = backup_root / time.strftime("photos-%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    if before_db is not None:
        (backup / pdb.DB_NAME).write_bytes(before_db)
    for fmt, data in before_files.items():
        (backup / pdb.thumb_name(fmt)).write_bytes(data)
    created: list[Path] = []
    try:
        for fmt, data in ithmb.items():
            target = folder / pdb.THUMBS_DIR / pdb.thumb_name(fmt)
            if fmt not in before_files:
                created.append(target)
            if before_files.get(fmt) != data:
                _atomic_write(target, data)
        _atomic_write(folder / pdb.DB_NAME, db_bytes)
        if before_db is None:
            created.append(folder / pdb.DB_NAME)
    except Exception:
        for fmt, data in before_files.items():  # put everything back
            try:
                _atomic_write(folder / pdb.THUMBS_DIR / pdb.thumb_name(fmt), data)
            except OSError:
                log.exception("could not restore %s", fmt)
        if before_db is not None:
            try:
                _atomic_write(folder / pdb.DB_NAME, before_db)
            except OSError:
                log.exception("could not restore the photo database")
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return backup


def send_photos(sources: list[Path], device: DeviceInfo, db: Database, cancel: CancelToken,
                progress: Callable[[float | None, str], None] | None = None,
                backup_root: Path | None = None) -> PhotoReport:
    """Make thumbnails of each picture and add them to the iPod's photo database in one safe write."""
    report = PhotoReport()
    problem = photos_problem(device)
    if problem:
        raise OSError(problem)
    from podbridge.core import paths as app_paths

    backup_root = backup_root or app_paths.backup_dir()
    folder = device.mount_point / pdb.PHOTOS_DIR
    before_db, before_files = pdb.read_files(folder)
    known = set()
    if before_db is not None:
        known = {p.image_id for p in pdb.parse(before_db).photos}
    batch: list[tuple[Path, str, int, dict[int, bytes]]] = []
    n = len(sources)
    for index, src in enumerate(sources):
        if cancel.cancelled:
            report.cancelled = True
            break
        if progress:
            progress(index / n * 0.8, f"{index + 1}/{n} · {src.name}")
        try:
            size = src.stat().st_size
            fp = quick_fingerprint(src, size)
            rows = db.conn.execute("SELECT dest_rel FROM transfers WHERE device_uid=? AND destination=? AND fingerprint=?",
                                   (device.uid, DEST, fp)).fetchall()
            if any(r["dest_rel"].partition(":")[2].isdigit() and int(r["dest_rel"].partition(":")[2]) in known
                   for r in rows):
                report.already_present += 1
                continue
            batch.append((src, fp, size, pdb.make_thumbs(src)))
        except Cancelled:
            report.cancelled = True
            break
        except Exception as exc:  # noqa: BLE001 - one bad picture must not stop the rest
            log.exception("photo %s failed", src)
            report.failed.append((src, str(exc) or type(exc).__name__))
    if batch and not report.cancelled:
        need = sum(sum(len(v) for v in t.values()) for *_x, t in batch)
        if need + FREE_SPACE_BUFFER > shutil.disk_usage(device.mount_point).free:
            raise OSError("not enough free space on the iPod")
        plan = pdb.add_photos(before_db, before_files, [(size, thumbs) for _s, _f, size, thumbs in batch])
        if progress:
            progress(0.9, "")
        _write_set(folder, plan.db, plan.ithmb, backup_root, before_db, before_files)
        with db.transaction() as conn:
            for (src, fp, size, _t), image_id in zip(batch, plan.image_ids):
                conn.execute(
                    """INSERT INTO transfers (device_uid, destination, source_path, fingerprint, dest_rel,
                       size, sha256, verified_at) VALUES (?,?,?,?,?,?,?,?)
                       ON CONFLICT(device_uid, destination, dest_rel) DO UPDATE SET
                       source_path=excluded.source_path, fingerprint=excluded.fingerprint,
                       size=excluded.size, sha256=excluded.sha256, verified_at=excluded.verified_at""",
                    (device.uid, DEST, str(src), fp, f"photo:{image_id}", size, "", time.time()))
                report.copied += 1
                report.bytes_copied += size
                report.dests.append(f"photo:{image_id}")
    if progress:
        progress(1.0, "")
    return report


def delete_apple_photos(device: DeviceInfo, image_ids: list[int], db: Database | None = None,
                        backup_root: Path | None = None) -> tuple[int, list[str]]:
    """Remove pictures from the iPod's photo database (the caller has asked the user). Their thumbnail slots stay in
    the files, unused, so every other picture keeps working."""
    from podbridge.core import paths as app_paths

    folder = device.mount_point / pdb.PHOTOS_DIR
    try:
        before_db, before_files = pdb.read_files(folder)
        if before_db is None:
            return 0, ["the iPod has no photo database"]
        present = {p.image_id for p in pdb.parse(before_db).photos}
        wanted = {i for i in image_ids if i in present}
        if not wanted:
            return 0, []
        new = pdb.remove_photos(before_db, wanted)
        _write_set(folder, new, before_files, backup_root or app_paths.backup_dir(), before_db, before_files)
    except (OSError, pdb.PhotoDBError) as exc:
        return 0, [str(exc) or type(exc).__name__]
    if db is not None:
        with db.transaction() as conn:
            for i in wanted:
                conn.execute("DELETE FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                             (device.uid, DEST, f"photo:{i}"))
    return len(wanted), []
