"""Put photos on a Rockbox iPod: baseline JPEG files in <iPod>/Photos, opened with Rockbox's Image Viewer.

Pictures are fitted inside 640x480 (the iPod Video 5G screen is 320x240; a bigger picture lets you zoom, a much bigger
one only makes the plugin slow or run out of memory), rotated according to their EXIF tag and saved as baseline
JPEG. Sources are only read; the iPod only receives new, verified files (never overwritten).

Status: Experimental - files are checked after conversion; viewing on real hardware is up to the owner's test."""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.repository import quick_fingerprint
from podbridge.transfer_queue.paths import sanitize_component
from podbridge.transfer_queue.rockbox import FREE_SPACE_BUFFER, _copy_verified, _safe_dest, _unique_dest

log = logging.getLogger(__name__)

DEST = "rockbox-photo"
PHOTO_DIR = "Photos"
MAX_SIZE = (640, 480)
QUALITY = 85
PHOTO_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"})
DEVICE_PHOTO_EXTENSIONS = frozenset({".jpg", ".jpeg", ".bmp", ".png", ".ppm", ".gif"})


def convert(src: Path, dst: Path) -> tuple[int, int]:
    """Fit ``src`` inside 640x480 and save it as baseline JPEG at ``dst``. Returns the new size."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            flat = Image.new("RGB", im.size, (0, 0, 0))
            flat.paste(im.convert("RGBA"), mask=im.convert("RGBA").getchannel("A"))
            im = flat
        else:
            im = im.convert("RGB")
        im.thumbnail(MAX_SIZE, Image.Resampling.LANCZOS)
        im.save(dst, "JPEG", quality=QUALITY, progressive=False, optimize=False)
        return im.size


def verify_output(path: Path) -> bool:
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            return im.format == "JPEG" and 0 < im.width <= MAX_SIZE[0] and 0 < im.height <= MAX_SIZE[1]
    except (OSError, ValueError):
        return False


@dataclass
class PhotoReport:
    copied: int = 0
    already_present: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes_copied: int = 0
    cancelled: bool = False
    dests: list[str] = field(default_factory=list)


def send_photos(sources: list[Path], device: DeviceInfo, db: Database, cancel: CancelToken,
                progress: Callable[[float | None, str], None] | None = None,
                work_dir: Path | None = None) -> PhotoReport:
    """Convert each picture and copy it to <iPod>/Photos/<name>.jpg (verified; never overwrites)."""
    root = device.mount_point
    report = PhotoReport()
    work = work_dir or Path(tempfile.mkdtemp(prefix="podbridge-photo-"))
    work.mkdir(parents=True, exist_ok=True)
    n = len(sources)
    try:
        for index, src in enumerate(sources):
            if cancel.cancelled:
                report.cancelled = True
                break
            if progress:
                progress(index / n, f"{index + 1}/{n} · {src.name}")
            try:
                size = src.stat().st_size
                fp = quick_fingerprint(src, size)
                known = db.conn.execute(
                    "SELECT dest_rel FROM transfers WHERE device_uid=? AND destination=? AND fingerprint=?",
                    (device.uid, DEST, fp)).fetchall()
                if any(_safe_dest(root, r["dest_rel"]).is_file() for r in known):
                    report.already_present += 1
                    continue
                out = work / f"p{index}.jpg"
                convert(src, out)
                if not verify_output(out):
                    raise OSError("converted picture failed the check")
                need = out.stat().st_size
                if need + FREE_SPACE_BUFFER > shutil.disk_usage(root).free:
                    raise OSError("not enough free space on the iPod")
                rel = f"{PHOTO_DIR}/{sanitize_component(src.stem, 'Photo')}.jpg"
                dest = _safe_dest(root, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = _unique_dest(dest)
                    rel = dest.relative_to(root.resolve()).as_posix()
                sha = _copy_verified(out, dest, cancel, lambda _b: None)
                with db.transaction() as conn:
                    conn.execute(
                        """INSERT INTO transfers (device_uid, destination, source_path, fingerprint, dest_rel,
                           size, sha256, verified_at) VALUES (?,?,?,?,?,?,?,?)
                           ON CONFLICT(device_uid, destination, dest_rel) DO UPDATE SET
                           source_path=excluded.source_path, fingerprint=excluded.fingerprint,
                           size=excluded.size, sha256=excluded.sha256, verified_at=excluded.verified_at""",
                        (device.uid, DEST, str(src), fp, rel, need, sha, time.time()))
                report.copied += 1
                report.bytes_copied += need
                report.dests.append(rel)
                out.unlink(missing_ok=True)
            except Cancelled:
                report.cancelled = True
                break
            except Exception as exc:  # noqa: BLE001 - one bad picture must not stop the rest
                log.exception("photo %s failed", src)
                report.failed.append((src, str(exc) or type(exc).__name__))
    finally:
        if work_dir is None:
            shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(1.0, "")
    return report


@dataclass(frozen=True)
class DevicePhoto:
    rel: str
    size: int
    mtime: float


def list_device_photos(device: DeviceInfo) -> list[DevicePhoto]:
    folder = device.mount_point / PHOTO_DIR
    found = []
    try:
        for p in sorted(folder.rglob("*"), key=lambda p: p.name.lower()):
            if p.is_file() and p.suffix.lower() in DEVICE_PHOTO_EXTENSIONS:
                st = p.stat()
                found.append(DevicePhoto(p.relative_to(device.mount_point).as_posix(), st.st_size, st.st_mtime))
    except OSError:
        pass
    return found


def delete_device_photos(device: DeviceInfo, rels: list[str], db: Database | None = None) -> tuple[int, list[str]]:
    """Delete the named files, only inside <iPod>/Photos. The caller has asked the user first."""
    root = device.mount_point.resolve()
    allowed = (root / PHOTO_DIR).resolve()
    deleted, errors = 0, []
    for rel in rels:
        try:
            path = root / rel
            if path.is_symlink() or path.suffix.lower() not in DEVICE_PHOTO_EXTENSIONS:
                raise ValueError("not a picture file")
            real = path.resolve()
            if not real.is_relative_to(allowed):
                raise ValueError("outside the Photos folder")
            real.unlink()
            deleted += 1
            if db is not None:
                with db.transaction() as conn:
                    conn.execute("DELETE FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                                 (device.uid, DEST, rel))
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {exc}")
    return deleted, errors
