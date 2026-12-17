"""Send music to an iPod that runs the original Apple firmware: verified copy + safe iTunesDB update. Qt-free.

What it does (Experimental; verified on one iPod Video 5G, audio only):
* lossless sources (FLAC, APE, WavPack, WAV/AIFF, DSD) become ALAC in an .m4a file (16-bit, <= 48 kHz); AAC/ALAC
  .m4a files are copied unchanged. MP3 is copied unchanged (CBR verified on hardware, VBR untested); other lossy formats are skipped;
* each file gets an iTunes-style name (iPod_Control/Music/Fxx/ABCD.m4a), is written to a temp name, read back and
  SHA-256 verified, then renamed; nothing existing is overwritten;
* only after every file is verified is the database updated: backup first, new database written to a temp file,
  re-read and compared with the old one, then swapped in; on any doubt the old database is put back and the
  files this run created are removed again.
"""

from __future__ import annotations

import logging
import os
import random
import shutil
import string
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.apple_firmware import artwork as art
from podbridge.apple_firmware import dbadd, dbplaylist, dbremove, playcounts
from podbridge.apple_firmware.dbtree import DBTreeError, parse_tree, serialize_tree, validate_tree
from podbridge.apple_firmware.itunesdb import ITunesDBError, parse_itunesdb
from podbridge.artwork.covers import find_cover_bytes
from podbridge.audio_engine import ffmpeg
from podbridge.backup.device_backup import backup_device_metadata
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.models import ScannedAlbum, ScannedTrack
from podbridge.music_library.repository import quick_fingerprint
from podbridge.transfer_queue.rockbox import FREE_SPACE_BUFFER, _copy_verified, _sha256

log = logging.getLogger(__name__)

DEST = "apple"
ITUNESDB_REL = "iPod_Control/iTunes/iTunesDB"
MUSIC_REL = "iPod_Control/Music"
ARTWORK_REL = "iPod_Control/Artwork"
LOSSLESS_CODECS = frozenset({"flac", "ape", "wavpack", "dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar", "dsd_msbf_planar",
                             "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_s16be", "pcm_s24be", "pcm_f32le"})
LOSSLESS_EXT = frozenset({".flac", ".ape", ".wv", ".wav", ".aif", ".aiff", ".dsf"})
FILETYPE_DESC = {"alac": "Apple Lossless audio file", "aac": "AAC audio file", "mp3": "MPEG audio file"}
# MP3 passthrough: one CBR track was played on the owner's Video 5G (stock firmware) on 2026-12-16.
# Still Experimental: VBR files and other iPod models are untested.
MP3_VERIFIED = True


@dataclass
class AppleItem:
    track: ScannedTrack
    action: str  # "copy" (AAC/ALAC m4a as is), "alac" (convert), "skip"
    reason: str = ""


@dataclass
class AppleReport:
    added: int = 0
    already_present: int = 0
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    converted: int = 0
    bytes_copied: int = 0
    backup: Path | None = None
    covers: int = 0  # cover pictures added to the iPod's artwork database
    cover_note: str | None = None  # why covers were not added, when they were wanted
    db_error: str | None = None  # set when the database was NOT changed
    cancelled: bool = False


def database_problem(device: DeviceInfo) -> str | None:
    """None when this iPod's database can be extended by PodBridge, else a short reason."""
    try:
        data = (device.mount_point / ITUNESDB_REL).read_bytes()
        parse_itunesdb(data)
        dbadd.check_writable(parse_tree(data))
    except (OSError, ITunesDBError, DBTreeError) as exc:
        return str(exc) or type(exc).__name__
    return None


def plan_apple(albums: list[ScannedAlbum]) -> list[AppleItem]:
    items: list[AppleItem] = []
    for album in albums:
        for t in album.tracks:
            ext = t.path.suffix.lower()
            codec = (t.codec or "").lower()
            if ext in (".m4a", ".mp4") and codec in ("aac", "alac"):
                items.append(AppleItem(t, "copy"))
            elif MP3_VERIFIED and ext == ".mp3" and codec == "mp3":
                items.append(AppleItem(t, "copy"))
            elif t.lossless or codec in LOSSLESS_CODECS or ext in LOSSLESS_EXT:
                items.append(AppleItem(t, "alac"))
            else:
                items.append(AppleItem(t, "skip", "lossy format not supported for Apple firmware yet"))
    return items


def _target_rate(t: ScannedTrack) -> int | None:
    """Sample rate to resample to, or None to keep the source's (the stock firmware plays ALAC up to 48 kHz)."""
    sr = t.sample_rate or 0
    if sr and sr <= 48000 and (t.codec or "").lower() not in ("dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar", "dsd_msbf_planar"):
        return None
    return 44100


def _new_location(root: Path, used: set[str], rng: random.Random, ext: str = ".m4a") -> tuple[Path, str]:
    for _ in range(1000):
        folder = f"F{rng.randrange(50):02d}"
        name = "".join(rng.choices(string.ascii_uppercase, k=4)) + ext
        rel = f"{MUSIC_REL}/{folder}/{name}"
        loc = ":" + rel.replace("/", ":")
        if loc in used:
            continue
        path = root / rel
        if not path.exists():
            used.add(loc)
            return path, loc
    raise OSError("could not find a free file name on the iPod")


def _mp3_info(path: Path) -> tuple[int, int, bool]:
    """(sample rate, number of samples, variable bit rate?) of an MP3 file, read with Mutagen."""
    from mutagen.mp3 import BitrateMode, MP3

    info = MP3(path).info
    if not info.sample_rate or not info.length:
        raise OSError("could not read the copied file")
    return int(info.sample_rate), round(info.length * info.sample_rate), info.bitrate_mode == BitrateMode.VBR


def _same_tracks(a, b) -> bool:
    import dataclasses
    return dataclasses.asdict(a) == dataclasses.asdict(b)


def _replace_with_retry(tmp: Path, live: Path, attempts: int = 5) -> None:
    """os.replace, retried briefly: on Windows an antivirus or indexer may hold the file open for a moment."""
    for n in range(attempts):
        try:
            os.replace(tmp, live)
            return
        except PermissionError:
            if n == attempts - 1:
                raise
            time.sleep(0.2 * (n + 1))


def _swap(live: Path, data: bytes, original: bytes) -> None:
    """Replace ``live`` by ``data`` through a temp file, verifying before and after. Raises on any doubt."""
    tmp = live.with_name(live.name + ".podbridge-tmp")
    try:
        with tmp.open("wb") as w:
            w.write(data)
            w.flush()
            os.fsync(w.fileno())
        if tmp.read_bytes() != data:
            raise OSError(f"verification failed: {live.name} read back from the iPod differs")
        if live.read_bytes() != original:
            raise OSError(f"{live.name} changed on the iPod while PodBridge was working; nothing was written")
        _replace_with_retry(tmp, live)
        if live.read_bytes() != data:
            raise OSError(f"verification failed after replacing {live.name}")
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _prepare_artwork(mount: Path, root, track_ids: list[int], covers: list[bytes | None]):
    """Artwork files extended with the covers, or (None, reason). Does not write anything."""
    wanted = [(i, c) for i, c in zip(track_ids, covers) if c]
    if not wanted:
        return None, None
    folder = mount / ARTWORK_REL
    try:
        db_bytes = (folder / "ArtworkDB").read_bytes()
        thumbs = {fmt: (folder / f"F{fmt}_1.ithmb").read_bytes() for fmt in art.FORMATS}
    except OSError:
        return None, "the iPod has no artwork database in the format PodBridge knows"
    by_id = {int.from_bytes(t.header[dbadd.O_ID:dbadd.O_ID + 4], "little"): t for t in root.find(b"mhit")}
    pairs = [(bytes(by_id[i].header[dbadd.O_DBID:dbadd.O_DBID + 8]), c) for i, c in wanted]
    try:
        result = art.add_covers(db_bytes, thumbs, pairs)
        old_ids = set(art.image_ids_in_use(db_bytes).values())
    except Exception as exc:  # noqa: BLE001 - covers are optional; the music still goes through
        log.warning("covers not added", exc_info=True)
        return None, str(exc) or type(exc).__name__
    links = {d: i for (d, _c), i in zip(pairs, result.image_ids)}
    art.link_tracks(root, links, old_ids)
    return (result, db_bytes, thumbs), None


def write_tracks_to_database(device: DeviceInfo, new: list[dbadd.NewTrack], backup_root: Path,
                             covers: list[bytes | None] | None = None) -> tuple[Path, str, int, str | None]:
    """Add ``new`` (and optionally their cover pictures) to the device. Returns (backup dir, new-database sha,
    covers added, reason covers were not added). Raises on any problem BEFORE a live file is replaced; if a swap
    itself goes wrong every file already replaced is put back."""
    mount = device.mount_point
    live = mount / ITUNESDB_REL
    original = live.read_bytes()
    before = parse_itunesdb(original)
    snapshot = backup_device_metadata(device, backup_root, force=True)
    if snapshot is None or not (snapshot / "iPod_Control" / "iTunes" / "iTunesDB").is_file():
        raise OSError("could not back up the iPod database; nothing was changed")
    root = parse_tree(original)
    ids = [dbadd.add_track(root, nt) for nt in new]
    prepared, cover_note = _prepare_artwork(mount, root, ids, covers or [None] * len(new))
    problems = validate_tree(root)
    if problems:
        raise DBTreeError("; ".join(problems[:3]))
    data = serialize_tree(root)
    after = parse_itunesdb(data)
    old = {t.id: t for t in before.tracks}
    if len(after.tracks) != len(before.tracks) + len(new):
        raise DBTreeError("new database has an unexpected number of tracks")
    for t in after.tracks:
        if t.id not in ids and (t.id not in old or not _same_tracks(old[t.id], t)):
            raise DBTreeError("an existing track would change; database not written")
    # (path, original bytes) of every file replaced so far, newest last, for the rollback
    done: list[tuple[Path, bytes]] = []
    n_covers = 0
    try:
        if prepared is not None:
            result, art_original, thumbs_original = prepared
            folder = mount / ARTWORK_REL
            for fmt in art.FORMATS:  # thumbnails first: nothing points at the new slots yet
                f = folder / f"F{fmt}_1.ithmb"
                _swap(f, result.ithmb[fmt], thumbs_original[fmt])
                done.append((f, thumbs_original[fmt]))
            f = folder / "ArtworkDB"
            _swap(f, result.db, art_original)
            done.append((f, art_original))
            n_covers = len(result.image_ids)
        _swap(live, data, original)
        done.append((live, original))
    except BaseException:
        for path, content in reversed(done):  # put the original bytes back
            try:
                if path.read_bytes() != content:
                    path.write_bytes(content)
            except OSError:
                log.exception("could not restore %s; backup is at %s", path, snapshot)
        raise
    return snapshot, _sha256(live, CancelToken()), n_covers, cover_note


def execute_apple(
    items: list[AppleItem],
    device: DeviceInfo,
    db: Database,
    cancel: CancelToken,
    backup_root: Path,
    progress: Callable[[float | None, str], None] | None = None,
    work_dir: Path | None = None,
    rng: random.Random | None = None,
) -> AppleReport:
    rep = AppleReport()
    mount = device.mount_point
    rng = rng or random.Random()
    work = work_dir or Path(tempfile.mkdtemp(prefix="podbridge-apple-"))
    work.mkdir(parents=True, exist_ok=True)
    todo = []
    for it in items:
        if it.action == "skip":
            rep.skipped.append((it.track.path, it.reason))
        else:
            todo.append(it)
    if not todo:
        return rep
    if ffmpeg.find_tool("ffmpeg") is None and any(i.action == "alac" for i in todo):
        for i in todo:
            rep.failed.append((i.track.path, "FFmpeg not found"))
        return rep
    try:  # refuse early (before copying anything) when the database cannot be written
        live = mount / ITUNESDB_REL
        parse_itunesdb(live.read_bytes())
        probe = parse_tree(live.read_bytes())
        dbadd.check_writable(probe)
    except (OSError, ITunesDBError, DBTreeError) as exc:
        rep.db_error = str(exc) or type(exc).__name__
        return rep
    need = sum(i.track.size for i in todo)
    if need + FREE_SPACE_BUFFER > shutil.disk_usage(mount).free:
        rep.db_error = "not enough free space on the iPod"
        return rep

    used = {t.location for t in parse_itunesdb((mount / ITUNESDB_REL).read_bytes()).tracks}
    created: list[Path] = []
    new: list[tuple[dbadd.NewTrack, ScannedTrack, Path, str, str]] = []
    total = len(todo)
    try:
        for n, it in enumerate(todo, 1):
            cancel.raise_if_cancelled()
            t = it.track
            if progress:
                progress((n - 1) / total, f"{n}/{total} · {t.path.name}")
            try:
                fp = quick_fingerprint(t.path, t.size)
                row = db.conn.execute(
                    "SELECT dest_rel FROM transfers WHERE device_uid=? AND destination=? AND fingerprint=?",
                    (device.uid, DEST, fp)).fetchone()
                if row is not None and (mount / row["dest_rel"]).is_file() and \
                        ":" + row["dest_rel"].replace("/", ":") in used:
                    rep.already_present += 1
                    continue
                source = t.path
                if it.action == "alac":
                    source = work / f"alac-{n}.m4a"
                    ffmpeg.convert_to_alac(t.path, source, cancel, _target_rate(t))
                    rep.converted += 1
                is_mp3 = it.action == "copy" and t.path.suffix.lower() == ".mp3"
                dest, location = _new_location(mount, used, rng, ".mp3" if is_mp3 else ".m4a")
                sha = _copy_verified(source, dest, cancel, lambda _n: None)
                created.append(dest)
                vbr = False
                if is_mp3:
                    rate, samples, vbr = _mp3_info(dest)
                else:
                    info = ffmpeg.probe_audio(dest)
                    if info is None:
                        raise OSError("could not read the copied file")
                    rate, samples = info
                size = dest.stat().st_size
                length_ms = round(samples * 1000 / rate)
                kind = "mp3" if is_mp3 else "alac" if it.action == "alac" or (t.codec or "").lower() == "alac" else "aac"
                new.append((dbadd.NewTrack(
                    title=t.title or t.path.stem, artist=t.artist or t.album_artist or "Unknown Artist",
                    album=t.album or "Unknown Album", album_artist=t.album_artist or "",
                    genre=t.genre or "", location=location, size=size, length_ms=length_ms, sample_rate=rate,
                    bitrate_kbps=round(size * 8 / max(length_ms, 1)), sample_count=samples,
                    filetype_desc=FILETYPE_DESC[kind], kind=kind, vbr=vbr,
                    track_no=t.track_no or 0, track_total=t.track_total or 0, disc_no=t.disc_no or 1,
                    disc_total=t.disc_total or 1, year=t.year or 0), t, dest, fp, sha))
                rep.bytes_copied += size
                if source != t.path:
                    source.unlink(missing_ok=True)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the album
                log.exception("apple transfer of %s failed", t.path)
                rep.failed.append((t.path, str(exc) or type(exc).__name__))
        if not new:
            return rep
        cancel.raise_if_cancelled()
        if progress:
            progress(0.98, "iTunesDB")
        try:
            memo: dict[tuple[str, str], bytes | None] = {}
            covers: list[bytes | None] = []
            for nt, track, _d, _f, _s in new:
                key = (nt.album, nt.album_artist or nt.artist)
                if key not in memo:
                    memo[key] = find_cover_bytes(track.path, track.folder_artwork)
                covers.append(memo[key])
            rep.backup, _sha, rep.covers, rep.cover_note = write_tracks_to_database(
                device, [x[0] for x in new], backup_root, covers)
        except (OSError, ITunesDBError, DBTreeError, dbadd.DBAddError) as exc:
            rep.db_error = str(exc) or type(exc).__name__
            for path in created:  # the files of this run only; the database was not changed
                path.unlink(missing_ok=True)
            rep.bytes_copied = 0
            return rep
        with db.transaction() as conn:
            for nt, track, dest, fp, sha in new:
                conn.execute(
                    """INSERT OR REPLACE INTO transfers (device_uid, destination, source_path, fingerprint, dest_rel,
                       size, sha256, verified_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (device.uid, DEST, str(track.path), fp, nt.location.strip(":").replace(":", "/"),
                     nt.size, sha, time.time()))
        rep.added = len(new)
    except Cancelled:
        rep.cancelled = True
        for path in created:
            path.unlink(missing_ok=True)
        rep.bytes_copied = 0
    finally:
        shutil.rmtree(work, ignore_errors=True) if work_dir is None else None
    if progress:
        progress(1.0, "")
    return rep


@dataclass
class RemoveReport:
    removed: int = 0
    files_deleted: int = 0
    files_failed: list[tuple[str, str]] = field(default_factory=list)  # (iPod path, reason)
    covers_removed: int = 0
    notes: list[str] = field(default_factory=list)
    backup: Path | None = None
    db_error: str | None = None  # set when the database was NOT changed


def _music_file(mount: Path, location: str) -> Path | None:
    """The audio file a database location points to, only if it really lies inside iPod_Control/Music."""
    rel = location.strip(":").replace(":", "/")
    base = (mount / MUSIC_REL).resolve()
    path = mount / rel
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(base):
            return None
    except OSError:
        return None
    return path


def remove_from_ipod(device: DeviceInfo, track_ids: list[int], db: Database, backup_root: Path) -> RemoveReport:
    """Remove these tracks from the iPod's Apple database, then delete their audio files.

    Order: back up, build and verify the new files, replace the artwork database, the play counts and last the
    iTunesDB (any failure puts every replaced file back and deletes nothing), and only then delete the audio files
    that no remaining track uses. The caller has already asked the user to confirm.
    """
    rep = RemoveReport()
    mount = device.mount_point
    live = mount / ITUNESDB_REL
    try:
        original = live.read_bytes()
        before = parse_itunesdb(original)
        root = parse_tree(original)
        result = dbremove.remove_tracks(root, set(track_ids))
        problems = validate_tree(root)
        if problems:
            raise DBTreeError("; ".join(problems[:3]))
        data = serialize_tree(root)
        after = parse_itunesdb(data)
        old = {t.id: t for t in before.tracks}
        if len(after.tracks) != len(before.tracks) - len(track_ids):
            raise DBTreeError("new database has an unexpected number of tracks")
        for t in after.tracks:
            if t.id in track_ids or t.id not in old or not _same_tracks(old[t.id], t):
                raise DBTreeError("a track that should stay would change; database not written")
        remaining = {t.location for t in after.tracks}
        snapshot = backup_device_metadata(device, backup_root, force=True)
        if snapshot is None or not (snapshot / "iPod_Control" / "iTunes" / "iTunesDB").is_file():
            raise OSError("could not back up the iPod database; nothing was changed")
        rep.backup = snapshot

        swaps: list[tuple[Path, bytes, bytes]] = []  # (file, new bytes, current bytes)
        art_file = mount / ARTWORK_REL / "ArtworkDB"
        if result.image_ids and art_file.is_file():
            try:
                art_old = art_file.read_bytes()
                swaps.append((art_file, art.remove_images(art_old, result.image_ids), art_old))
                rep.covers_removed = len(result.image_ids)
            except Exception as exc:  # noqa: BLE001 - leftover covers are harmless; the removal still goes ahead
                log.warning("artwork database not changed", exc_info=True)
                rep.notes.append(f"covers: {exc}")
        counts_file = mount / "iPod_Control" / "iTunes" / "Play Counts"
        if counts_file.is_file():
            try:
                counts_old = counts_file.read_bytes()
                swaps.append((counts_file, playcounts.drop_entries(counts_old, result.positions), counts_old))
            except Exception as exc:  # noqa: BLE001
                log.warning("Play Counts not changed", exc_info=True)
                rep.notes.append(f"Play Counts: {exc}")
        swaps.append((live, data, original))
    except (OSError, ITunesDBError, DBTreeError, dbadd.DBAddError) as exc:
        rep.db_error = str(exc) or type(exc).__name__
        return rep

    done: list[tuple[Path, bytes]] = []
    try:
        for path, new_bytes, current in swaps:
            _swap(path, new_bytes, current)
            done.append((path, current))
    except BaseException as exc:
        for path, content in reversed(done):  # put the original bytes back
            try:
                if path.read_bytes() != content:
                    path.write_bytes(content)
            except OSError:
                log.exception("could not restore %s; backup is at %s", path, rep.backup)
        if isinstance(exc, Exception):
            rep.db_error = str(exc) or type(exc).__name__
            rep.covers_removed = 0
            return rep
        raise
    rep.removed = len(track_ids)

    for location in result.locations:
        if location in remaining:  # another track still uses this file
            continue
        path = _music_file(mount, location)
        if path is None:
            rep.files_failed.append((location, "outside the iPod's music folder"))
            continue
        try:
            path.unlink()
            rep.files_deleted += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            rep.files_failed.append((location.strip(":").replace(":", "/"), str(exc)))
    gone_rel = [loc.strip(":").replace(":", "/") for loc in result.locations]
    with db.transaction() as conn:
        for rel in gone_rel:
            conn.execute("DELETE FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                         (device.uid, DEST, rel))
    return rep


def read_playlists(device: DeviceInfo) -> list[dbplaylist.PlaylistInfo]:
    """The playlists in the iPod's database (read-only)."""
    return dbplaylist.list_playlists(parse_tree((device.mount_point / ITUNESDB_REL).read_bytes()))


def edit_playlists(device: DeviceInfo, edit, backup_root: Path) -> Path:
    """Apply ``edit(root)`` (a change from ``dbplaylist``) to the iPod's database. Backs the database up first,
    checks that no track changed, replaces the file atomically and puts the old bytes back if anything fails.
    Returns the backup folder. Raises before the live file is touched if the change is not safe."""
    live = device.mount_point / ITUNESDB_REL
    original = live.read_bytes()
    before = parse_itunesdb(original)
    root = parse_tree(original)
    edit(root)
    problems = validate_tree(root)
    if problems:
        raise DBTreeError("; ".join(problems[:3]))
    data = serialize_tree(root)
    after = parse_itunesdb(data)
    if len(after.tracks) != len(before.tracks) or not all(
            _same_tracks(a, b) for a, b in zip(before.tracks, after.tracks)):
        raise DBTreeError("a playlist change would alter the tracks; database not written")
    snapshot = backup_device_metadata(device, backup_root, force=True)
    if snapshot is None or not (snapshot / "iPod_Control" / "iTunes" / "iTunesDB").is_file():
        raise OSError("could not back up the iPod database; nothing was changed")
    try:
        _swap(live, data, original)
    except BaseException:
        try:
            if live.read_bytes() != original:
                live.write_bytes(original)
        except OSError:
            log.exception("could not restore %s; backup is at %s", live, snapshot)
        raise
    return snapshot
