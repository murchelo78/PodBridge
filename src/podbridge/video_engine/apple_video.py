"""Videos for the original Apple firmware (iPod Video 5G): H.264 Baseline in .m4v, listed under Videos.

Format (Apple's iPod video limits: H.264 Baseline, Level 1.3, up to 320x240, about 768 kbit/s) with what was
learned on the owner's iPod Video 5G: black bars whose height is not a multiple of 16 produced block errors, so the
picture is scaled to dimensions that are multiples of 16 and no bars are added (the iPod centres it itself);
one reference frame, no B-frames, a key frame every second.

Status: Experimental - verified with one clip on one iPod Video 5G (stock firmware). Sources are only read."""

from __future__ import annotations

import logging
import random
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.apple_firmware import dbadd
from podbridge.apple_firmware.dbtree import DBTreeError, parse_tree
from podbridge.apple_firmware.itunesdb import ITunesDBError, parse_itunesdb
from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.repository import quick_fingerprint
from podbridge.transfer_queue import apple as ap
from podbridge.transfer_queue.rockbox import FREE_SPACE_BUFFER, _copy_verified
from podbridge.video_engine import rockbox_video as rv

log = logging.getLogger(__name__)

DEST = "apple-video"
MAX_W, MAX_H = 320, 240
QUALITY = {  # name -> (video kbit/s, audio kbit/s); the Level 1.3 limit is 768 kbit/s for the video
    "low": (350, 96),
    "medium": (600, 128),
    "high": (700, 128),
}
FPS = 24
ALBUM = "Videos"


def target_size(width: int | None, height: int | None) -> tuple[int, int]:
    """Fit inside 320x240, keep the aspect ratio as far as possible, both sides a multiple of 16."""
    if not width or not height:
        return MAX_W, MAX_H
    scale = min(MAX_W / width, MAX_H / height, 1.0)
    w = max(16, min(MAX_W, round(width * scale / 16) * 16))
    h = max(16, min(MAX_H, round(height * scale / 16) * 16))
    return w, h


def ffmpeg_args(ffmpeg_path: str, src: Path, dst: Path, info: rv.VideoInfo | None, quality: str) -> list[str]:
    v_kbps, a_kbps = QUALITY.get(quality, QUALITY["medium"])
    w, h = target_size(info.width if info else None, info.height if info else None)
    args = [ffmpeg_path, "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0"]
    if info is None or info.has_audio:
        args += ["-map", "0:a:0?"]
    args += ["-sn", "-dn", "-vf", f"scale={w}:{h}:flags=lanczos,setsar=1,fps={FPS}",
             "-c:v", "libx264", "-profile:v", "baseline", "-level", "1.3", "-refs", "1", "-bf", "0",
             "-x264opts", f"cabac=0:keyint={FPS}", "-pix_fmt", "yuv420p",
             "-b:v", f"{v_kbps}k", "-maxrate", f"{v_kbps + 100}k", "-bufsize", f"{v_kbps + 100}k",
             "-c:a", "aac", "-b:a", f"{a_kbps}k", "-ar", "44100", "-ac", "2",
             "-movflags", "+faststart", "-f", "mp4", "-progress", "pipe:1", "-nostats", str(dst)]
    return args


def verify_output(path: Path) -> bool:
    """H.264 video no larger than the iPod screen, sides multiples of 16."""
    info = rv.probe(path)
    if info is None or not info.width or not info.height:
        return False
    if not (16 <= info.width <= MAX_W and 16 <= info.height <= MAX_H and info.width % 16 == 0 and info.height % 16 == 0):
        return False
    try:
        out = ffmpeg.run([ffmpeg.find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name", "-of", "csv=p=0", path])
    except ffmpeg.FFmpegError:
        return False
    return out.strip() == "h264"


def title_from(path: Path) -> str:
    return " ".join(path.stem.replace("_", " ").split()) or "Video"


@dataclass
class AppleVideoReport:
    added: int = 0
    already_present: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes_copied: int = 0
    backup: Path | None = None
    db_error: str | None = None  # set when the database was NOT changed
    cancelled: bool = False


def send_videos_apple(sources: list[Path], device: DeviceInfo, db: Database, cancel: CancelToken, quality: str,
                      backup_root: Path, progress: Callable[[float | None, str], None] | None = None,
                      work_dir: Path | None = None, rng: random.Random | None = None) -> AppleVideoReport:
    """Convert each source to H.264 .m4v, copy it into iPod_Control/Music (verified) and add it to the iTunesDB
    as a movie. The database is backed up first; on any error the files of this run are removed again."""
    rep = AppleVideoReport()
    mount = device.mount_point
    rng = rng or random.Random()
    if ffmpeg.find_tool("ffmpeg") is None or ffmpeg.find_tool("ffprobe") is None:
        rep.db_error = "FFmpeg not found"
        return rep
    try:
        live = mount / ap.ITUNESDB_REL
        parse_itunesdb(live.read_bytes())
        dbadd.check_writable(parse_tree(live.read_bytes()))
    except (OSError, ITunesDBError, DBTreeError) as exc:
        rep.db_error = str(exc) or type(exc).__name__
        return rep
    work = work_dir or Path(tempfile.mkdtemp(prefix="podbridge-avideo-"))
    work.mkdir(parents=True, exist_ok=True)
    used = {t.location for t in parse_itunesdb((mount / ap.ITUNESDB_REL).read_bytes()).tracks}
    created: list[Path] = []
    new: list[tuple[dbadd.NewTrack, Path, str, str, str]] = []
    n = len(sources)
    try:
        for index, src in enumerate(sources):
            cancel.raise_if_cancelled()

            def say(fraction: float, text: str, index=index) -> None:
                if progress:
                    progress((index + fraction) / n * 0.95, f"{index + 1}/{n} · {text}")

            try:
                size = src.stat().st_size
                fp = quick_fingerprint(src, size)
                row = db.conn.execute(
                    "SELECT dest_rel FROM transfers WHERE device_uid=? AND destination=? AND fingerprint=?",
                    (device.uid, DEST, fp)).fetchone()
                if row is not None and (mount / row["dest_rel"]).is_file() and \
                        ":" + row["dest_rel"].replace("/", ":") in used:
                    rep.already_present += 1
                    continue
                info = rv.probe(src)
                if info is None:
                    raise ffmpeg.FFmpegError("no video stream (or ffprobe missing)")
                out = work / f"v{index}.m4v"
                say(0.0, f"{src.name} → H.264")
                rv.convert(src, out, info, quality, cancel, lambda f, s=src: say(f * 0.9, f"{s.name} → H.264"),
                           build=ffmpeg_args)
                if not verify_output(out):
                    raise ffmpeg.FFmpegError("converted file failed the check")
                need = out.stat().st_size
                if need + FREE_SPACE_BUFFER > shutil.disk_usage(mount).free:
                    raise OSError("not enough free space on the iPod")
                dest, location = ap._new_location(mount, used, rng, ".m4v")
                say(0.9, f"{src.name} → iPod")
                sha = _copy_verified(out, dest, cancel, lambda _b: None)
                created.append(dest)
                length_ms = round((rv.probe(dest).duration or 0) * 1000)
                if length_ms <= 0:
                    raise OSError("could not read the copied file")
                final = dest.stat().st_size
                new.append((dbadd.NewTrack(
                    title=title_from(src), artist="", album=ALBUM, location=location, size=final,
                    length_ms=length_ms, sample_rate=44100, bitrate_kbps=round(final * 8 / max(length_ms, 1)),
                    filetype_desc="M4V video file", kind="video"), dest, fp, sha, str(src)))
                rep.bytes_copied += final
                out.unlink(missing_ok=True)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest
                log.exception("apple video %s failed", src)
                rep.failed.append((src, str(exc) or type(exc).__name__))
        if not new:
            return rep
        cancel.raise_if_cancelled()
        if progress:
            progress(0.97, "iTunesDB")
        try:
            rep.backup, _sha, _covers, _note = ap.write_tracks_to_database(device, [x[0] for x in new], backup_root)
        except (OSError, ITunesDBError, DBTreeError, dbadd.DBAddError) as exc:
            rep.db_error = str(exc) or type(exc).__name__
            for path in created:  # the files of this run only; the database was not changed
                path.unlink(missing_ok=True)
            rep.bytes_copied = 0
            return rep
        with db.transaction() as conn:
            for nt, _dest, fp, sha, source in new:
                conn.execute(
                    """INSERT OR REPLACE INTO transfers (device_uid, destination, source_path, fingerprint, dest_rel,
                       size, sha256, verified_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (device.uid, DEST, source, fp, nt.location.strip(":").replace(":", "/"), nt.size, sha,
                     time.time()))
        rep.added = len(new)
    except Cancelled:
        rep.cancelled = True
        for path in created:
            path.unlink(missing_ok=True)
        rep.bytes_copied = 0
    finally:
        if work_dir is None:
            shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(1.0, "")
    return rep
