"""Plan and execute verified transfers to a Rockbox iPod.

Guarantees:
* source files are only read; compatible audio is copied bit-for-bit (no transcoding);
* nothing is overwritten: a different file at the same destination gets a numbered name;
* every file is written to a temp name, flushed, read back and SHA-256 verified, then renamed;
* a transfer is only recorded (and reported) as done after that verification.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.audio_engine.ffmpeg import convert_to_flac
from podbridge.artwork.covers import find_cover_bytes, prepare_cover_jpeg
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.playlists.m3u import PlaylistEntry, build_m3u8, is_ours
from podbridge.tagging.writer import can_write, write_tags
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.models import ScannedAlbum, ScannedTrack
from podbridge.music_library.repository import quick_fingerprint
from podbridge.transfer_queue.paths import sanitize_component, track_filename

log = logging.getLogger(__name__)

# Extensions Rockbox can play natively. Everything else needs conversion (not in this version).
ROCKBOX_EXTENSIONS = frozenset(
    {".mp3", ".flac", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".ogg", ".oga", ".opus",
     ".wma", ".ape", ".wv", ".mpc"}
)
# Playable but CPU-heavy on PortalPlayer iPods; copied, but flagged to the user.
HEAVY_CODECS = frozenset({"ape", "opus"})
# Formats Rockbox cannot play but that can be converted losslessly-enough (DSD -> 16/44.1 FLAC).
CONVERTIBLE = {".dsf"}
FREE_SPACE_BUFFER = 50 * 1024 * 1024
PROGRESS_INTERVAL = 0.15  # seconds between progress updates
DEST = "rockbox"
_CHUNK = 1 << 20


@dataclass
class PlannedFile:
    track: ScannedTrack
    dest_rel: str  # POSIX path relative to the device root
    warning: str | None = None
    convert: bool = False  # needs FFmpeg conversion to FLAC first


@dataclass
class TransferPlan:
    music_root: str
    files: list[PlannedFile] = field(default_factory=list)
    unsupported: list[ScannedTrack] = field(default_factory=list)
    covers: dict[str, ScannedTrack] = field(default_factory=dict)  # album dir rel -> source track
    extras: list[tuple[str, bytes]] = field(default_factory=list)  # (dest_rel, content) small files

    @property
    def needs_ffmpeg(self) -> bool:
        return any(f.convert for f in self.files)

    @property
    def bytes_needed(self) -> int:
        return sum(f.track.size for f in self.files)


@dataclass
class TransferReport:
    copied: int = 0
    already_present: int = 0
    skipped_unsupported: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes_copied: int = 0
    cancelled: bool = False
    heavy: int = 0
    tagged: int = 0
    playlists: int = 0
    failed_dests: set = field(default_factory=set)
    superseded: list = field(default_factory=list)  # older PodBridge copies of the same source still on the iPod


class NotEnoughSpace(Exception):
    def __init__(self, need: int, free: int) -> None:
        super().__init__(f"need {need} bytes, {free} free")
        self.need, self.free = need, free


def build_plan(albums: list[ScannedAlbum], music_root: str) -> TransferPlan:
    plan = TransferPlan(music_root=music_root.strip("/"))
    used: set[str] = set()
    for album in albums:
        artist_dir = sanitize_component(album.album_artist, "Unknown Artist")
        album_dir = sanitize_component(album.album, "Unknown Album")
        base = "/".join(p for p in (plan.music_root, artist_dir, album_dir) if p)
        for track in album.tracks:
            ext = track.path.suffix.lower()
            convert = ext in CONVERTIBLE
            if ext not in ROCKBOX_EXTENSIONS and not convert:
                plan.unsupported.append(track)
                continue
            if convert:
                ext = ".flac"
            name = track_filename(track.track_no, track.disc_no, album.disc_count, track.title, ext)
            rel = f"{base}/{name}"
            n = 1
            while rel.lower() in used:  # two tracks mapping to the same name within this plan
                n += 1
                rel = f"{base}/{Path(name).stem} ({n}){ext}"
            used.add(rel.lower())
            warn = "heavy" if track.codec in HEAVY_CODECS else None
            plan.files.append(PlannedFile(track, rel, warn, convert))
        first = next((t for t in album.tracks
                      if t.path.suffix.lower() in ROCKBOX_EXTENSIONS | CONVERTIBLE), None)
        if first is not None:
            plan.covers[base] = first
    return plan


def _sha256(path: Path, cancel: CancelToken | None = None,
            on_bytes: Callable[[int], None] | None = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            if cancel:
                cancel.raise_if_cancelled()
            h.update(chunk)
            if on_bytes:
                on_bytes(len(chunk))
    return h.hexdigest()


def _safe_dest(root: Path, rel: str) -> Path:
    dest = (root / rel).resolve()
    dest.relative_to(root.resolve())  # raises ValueError if the path escapes the device
    return dest


def _copy_verified(src: Path, dest: Path, cancel: CancelToken, on_bytes: Callable[[int], None]) -> str:
    """Copy src -> dest atomically; returns the verified SHA-256."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".podbridge-{os.getpid()}-{dest.name}.part")
    h = hashlib.sha256()
    try:
        with src.open("rb") as r, tmp.open("wb") as w:
            for chunk in iter(lambda: r.read(_CHUNK), b""):
                cancel.raise_if_cancelled()
                h.update(chunk)
                w.write(chunk)
                on_bytes(len(chunk))
            w.flush()
            os.fsync(w.fileno())
        if _sha256(tmp, cancel, on_bytes) != h.hexdigest():  # read-back from the device
            raise OSError("verification failed: data read back from the iPod differs from source")
        os.replace(tmp, dest)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return h.hexdigest()


def _earlier_copies(db: Database, device: DeviceInfo, root: Path, source: Path, dest_rel: str) -> list[tuple[str, str, int]]:
    """(dest_rel, sha256, size) of earlier verified copies of this source that are still on the iPod elsewhere."""
    rows = db.conn.execute(
        "SELECT dest_rel, sha256, size FROM transfers WHERE device_uid=? AND destination=? AND source_path=? AND dest_rel<>?",
        (device.uid, DEST, str(source), dest_rel)).fetchall()
    found = []
    for r in rows:
        try:
            if _safe_dest(root, r["dest_rel"]).is_file():
                found.append((r["dest_rel"], r["sha256"], r["size"]))
        except Exception:  # noqa: BLE001 - a bad recorded path just means "not found"
            continue
    return found


def _unique_dest(dest: Path) -> Path:
    n = 1
    candidate = dest
    while candidate.exists():
        n += 1
        candidate = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
    return candidate


def execute_plan(
    plan: TransferPlan,
    device: DeviceInfo,
    db: Database,
    cancel: CancelToken,
    progress: Callable[[float | None, str], None] | None = None,
    work_dir: Path | None = None,
    patches: dict[Path, dict[str, str]] | None = None,
    playlists: bool = False,
) -> TransferReport:
    root = device.mount_point
    report = TransferReport(skipped_unsupported=len(plan.unsupported))
    todo_bytes = plan.bytes_needed
    free = shutil.disk_usage(root).free
    if todo_bytes + FREE_SPACE_BUFFER > free:
        # Conservative: counts files already present too; refuse before touching anything.
        pending = 0
        for f in plan.files:
            rec = db.conn.execute(
                "SELECT 1 FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                (device.uid, DEST, f.dest_rel)).fetchone()
            if rec is None:
                pending += f.track.size
        if pending + FREE_SPACE_BUFFER > free:
            raise NotEnoughSpace(pending, free)

    # Progress counts every byte twice: once written, once read back for verification.
    done_bytes = 0
    total = max(todo_bytes * 2, 1)
    started = time.monotonic()
    last_report = 0.0
    current = ""

    def emit(force: bool = False) -> None:
        nonlocal last_report
        now = time.monotonic()
        if progress is None or (not force and now - last_report < PROGRESS_INTERVAL):
            return
        last_report = now
        fraction = min(done_bytes / total, 0.999)
        elapsed = max(now - started, 1e-6)
        rate = done_bytes / elapsed  # bytes of work per second
        eta = int((total - done_bytes) / rate) if done_bytes > 0 and rate > 0 else None
        text = f"{int(fraction * 100)}% · {current}"
        if done_bytes > 0:
            text += f" · {rate / 2 / 1e6:.1f} MB/s"
        if eta is not None:
            text += f" · {eta // 60}:{eta % 60:02d}"
        progress(fraction, text)

    def on_bytes(n: int) -> None:
        nonlocal done_bytes
        done_bytes += n
        emit()

    for index, item in enumerate(plan.files):
        if cancel.cancelled:
            report.cancelled = True
            break
        track = item.track
        current = track.path.name
        emit(force=True)
        try:
            dest = _safe_dest(root, item.dest_rel)
            fp = quick_fingerprint(track.path, track.size)
            known = db.conn.execute(
                "SELECT sha256 FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                (device.uid, DEST, item.dest_rel)).fetchone()
            source = track.path
            old_copies = _earlier_copies(db, device, root, track.path, item.dest_rel)
            patch = (patches or {}).get(track.path)
            if patch and not item.convert and not can_write(track.path):
                patch = None  # container cannot carry tags (e.g. WAV): copy unchanged
            if not (item.convert or patch) and old_copies and not dest.exists():
                # Same source already sent earlier to another folder (tags changed since): don't make a duplicate.
                src_hash = _sha256(track.path, cancel)
                if any(sha == src_hash and size == track.size for _rel, sha, size in old_copies):
                    report.already_present += 1
                    done_bytes += track.size * 2
                    continue
            if item.convert or patch:
                if dest.exists() and known is not None and _sha256(dest, cancel) == known["sha256"]:
                    report.already_present += 1
                    done_bytes += track.size * 2
                    continue
                work = work_dir or Path(tempfile.mkdtemp(prefix="podbridge-"))
                work.mkdir(parents=True, exist_ok=True)
                if item.convert:
                    source = work / f"conv-{index}.flac"
                    current = f"{track.path.name} → FLAC"
                    emit(force=True)
                    convert_to_flac(track.path, source, cancel)
                else:
                    source = work / f"tag-{index}{track.path.suffix.lower()}"
                    shutil.copyfile(track.path, source)  # the user's file is only read
                if patch:
                    write_tags(source, patch)  # tags go into the working copy, never the original
                    report.tagged += 1
            src_size = source.stat().st_size
            if dest.exists():
                src_hash = _sha256(source, cancel)
                if dest.stat().st_size == src_size and _sha256(dest, cancel) == src_hash:
                    report.already_present += 1
                    done_bytes += track.size * 2
                    _record(db, device, track, fp, item.dest_rel, src_hash)
                    continue
                # Different file already there: never overwrite, pick a free name.
                dest = _unique_dest(dest)
                item.dest_rel = dest.relative_to(root.resolve()).as_posix()
            elif known is not None:
                log.info("%s was transferred before but is gone from the iPod; copying again", item.dest_rel)
            sha = _copy_verified(source, dest, cancel, on_bytes)
            _record(db, device, track, fp, item.dest_rel, sha)
            report.copied += 1
            report.bytes_copied += src_size
            report.superseded.extend(rel for rel, _sha, _size in old_copies if rel != item.dest_rel)
            if item.warning:
                report.heavy += 1
            if source != track.path:
                source.unlink(missing_ok=True)
        except Cancelled:
            report.cancelled = True
            break
        except Exception as exc:
            log.exception("transfer of %s failed", track.path)
            report.failed.append((track.path, str(exc) or type(exc).__name__))
            report.failed_dests.add(item.dest_rel)

    if not report.cancelled:
        _write_extras(plan, root)
        if playlists:
            _write_playlists(plan, report, root)
        _write_covers(plan, root)
    if progress:
        progress(1.0, "")
    return report


def _record(db: Database, device: DeviceInfo, track: ScannedTrack, fp: str, rel: str, sha: str) -> None:
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO transfers (device_uid, destination, source_path, fingerprint, dest_rel,
               size, sha256, verified_at) VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(device_uid, destination, dest_rel) DO UPDATE SET
               source_path=excluded.source_path, fingerprint=excluded.fingerprint,
               size=excluded.size, sha256=excluded.sha256, verified_at=excluded.verified_at""",
            (device.uid, DEST, str(track.path), fp, rel, track.size, sha, time.time()),
        )


def _write_covers(plan: TransferPlan, root: Path) -> None:
    """cover.jpg (300x300 baseline) per album folder, only where none exists yet."""
    for album_rel, track in plan.covers.items():
        try:
            target = _safe_dest(root, f"{album_rel}/cover.jpg")
            if target.exists() or not target.parent.is_dir():
                continue
            raw = find_cover_bytes(track.path, track.folder_artwork)
            if not raw:
                continue
            target.write_bytes(prepare_cover_jpeg(raw))
        except Exception:
            log.warning("cover for %s could not be written", album_rel, exc_info=True)


def _write_extras(plan: TransferPlan, root: Path) -> None:
    """Small generated files (e.g. a UTF-8 .cue). Written atomically, never overwriting."""
    for rel, content in plan.extras:
        try:
            target = _safe_dest(root, rel)
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".podbridge-{os.getpid()}-{target.name}.part")
            tmp.write_bytes(content)
            os.replace(tmp, target)
        except Exception:
            log.warning("could not write %s", rel, exc_info=True)


PLAYLIST_DIR = "Playlists"  # Rockbox's default playlist folder, at the device root


def _write_playlists(plan: TransferPlan, report: TransferReport, root: Path) -> None:
    """One .m3u8 per album folder. Regenerates only playlists PodBridge wrote itself."""
    albums: dict[str, list[PlannedFile]] = {}
    for item in plan.files:
        if item.dest_rel not in report.failed_dests:
            albums.setdefault(item.dest_rel.rpartition("/")[0], []).append(item)
    for folder, items in albums.items():
        first = items[0].track
        artist = sanitize_component(first.album_artist or first.artist, "Unknown Artist")
        album = sanitize_component(first.album, "Unknown Album")
        rel = f"{PLAYLIST_DIR}/{sanitize_component(f'{artist} - {album}', 'Playlist')}.m3u8"
        entries = [PlaylistEntry(i.dest_rel, i.track.title, i.track.artist, i.track.duration_s) for i in items]
        try:
            content = build_m3u8(entries, rel)
            target = _safe_dest(root, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not is_ours(target.read_bytes()):
                target = _unique_dest(target)  # someone else's playlist: keep it
            tmp = target.with_name(f".podbridge-{os.getpid()}-{target.name}.part")
            tmp.write_bytes(content)
            os.replace(tmp, target)
            report.playlists += 1
        except Exception:
            log.warning("playlist %s could not be written", rel, exc_info=True)
