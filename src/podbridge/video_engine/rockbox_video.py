"""Convert videos for Rockbox's MPEG Player and put them on the iPod.

Format (from the Rockbox 4.0 manual, "MPEG Player": MPEG-1 / MPEG-2 video with MPEG audio in .mpg files):
MPEG-1 video + MP2 audio, MPEG-1 system stream, 320x240 (iPod Video 5G screen), letterboxed to keep the
aspect ratio. MPEG-1 is the lightest to decode on the iPod's CPU.

Status: Experimental - encoded files are checked with ffprobe, playback on real hardware is not tested yet.
Sources are only read; the iPod only receives new, verified files (never overwritten)."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.repository import quick_fingerprint
from podbridge.music_library.scanner import VIDEO_EXTENSIONS
from podbridge.transfer_queue.paths import sanitize_component
from podbridge.transfer_queue.rockbox import FREE_SPACE_BUFFER, _copy_verified, _safe_dest, _unique_dest

log = logging.getLogger(__name__)

DEST = "rockbox-video"
VIDEO_DIR = "Videos"
WIDTH, HEIGHT = 320, 240
QUALITY = {  # name -> (video kbit/s, audio kbit/s)
    "low": (350, 96),
    "medium": (600, 128),
    "high": (900, 160),
}
DEFAULT_QUALITY = "medium"
DEVICE_VIDEO_EXTENSIONS = frozenset({".mpg", ".mpeg"})


@dataclass(frozen=True)
class VideoInfo:
    duration: float | None
    width: int | None
    height: int | None
    fps: float | None
    has_audio: bool


def probe(path: Path) -> VideoInfo | None:
    """None when ffprobe is missing or the file has no video stream."""
    ffprobe = ffmpeg.find_tool("ffprobe")
    if ffprobe is None:
        return None
    try:
        out = ffmpeg.run([ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
        data = json.loads(out)
    except (ffmpeg.FFmpegError, ValueError):
        return None
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        return None
    fps = None
    try:
        num, _, den = str(video.get("avg_frame_rate", "0/1")).partition("/")
        fps = float(num) / float(den or 1) or None
    except (ValueError, ZeroDivisionError):
        pass
    try:
        duration = float(video.get("duration") or data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        duration = None
    return VideoInfo(duration, video.get("width"), video.get("height"), fps,
                     any(s.get("codec_type") == "audio" for s in streams))


def ffmpeg_args(ffmpeg_path: str, src: Path, dst: Path, info: VideoInfo | None, quality: str) -> list[str]:
    v_kbps, a_kbps = QUALITY.get(quality, QUALITY[DEFAULT_QUALITY])
    fps = 25 if info and info.fps and 24.6 <= info.fps <= 25.4 else 24  # light on the iPod's CPU
    vf = (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
          f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}")
    args = [ffmpeg_path, "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0"]
    if info is None or info.has_audio:
        args += ["-map", "0:a:0?"]
    args += ["-sn", "-dn", "-vf", vf, "-c:v", "mpeg1video", "-b:v", f"{v_kbps}k", "-maxrate", f"{v_kbps + 200}k",
             "-bufsize", "327680", "-g", str(fps), "-c:a", "mp2", "-b:a", f"{a_kbps}k", "-ar", "44100", "-ac", "2",
             "-f", "mpeg", "-progress", "pipe:1", "-nostats", str(dst)]
    return args


def convert(src: Path, dst: Path, info: VideoInfo | None, quality: str, cancel: CancelToken,
            on_fraction: Callable[[float], None] | None = None, build=None) -> None:
    """Encode src to a Rockbox-playable .mpg at dst (or with another argument builder, same signature as
    ``ffmpeg_args``). Raises FFmpegError / Cancelled."""
    exe = ffmpeg.require()
    dst.parent.mkdir(parents=True, exist_ok=True)
    args = (build or ffmpeg_args)(exe, src, dst, info, quality)
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), text=True,
                            encoding="utf-8", errors="replace")
    total = info.duration if info and info.duration else None
    err_lines: list[str] = []
    import threading

    def drain() -> None:
        for line in proc.stderr:  # type: ignore[union-attr]
            err_lines.append(line)

    t = threading.Thread(target=drain, daemon=True)
    t.start()
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel.cancelled:
                proc.kill()
                break
            if line.startswith("out_time_us=") and total and on_fraction:
                try:
                    on_fraction(min(int(line.split("=")[1]) / 1e6 / total, 1.0))
                except ValueError:
                    pass
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
        t.join(timeout=2)
    if cancel.cancelled:
        dst.unlink(missing_ok=True)
        raise Cancelled()
    if proc.returncode != 0:
        dst.unlink(missing_ok=True)
        tail = " ".join("".join(err_lines).strip().splitlines()[-3:])
        raise ffmpeg.FFmpegError(f"ffmpeg exited with {proc.returncode}: {tail}")


def verify_output(path: Path) -> bool:
    """The encoded file must really be MPEG video + (when the source had sound) MPEG audio."""
    info = probe(path)
    return info is not None and info.width == WIDTH and info.height == HEIGHT


@dataclass
class VideoReport:
    copied: int = 0
    already_present: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes_copied: int = 0
    cancelled: bool = False
    dests: list[str] = field(default_factory=list)


class NotEnoughSpace(Exception):
    def __init__(self, need: int, free: int) -> None:
        super().__init__(f"need {need} bytes, {free} free")
        self.need, self.free = need, free


def send_videos(sources: list[Path], device: DeviceInfo, db: Database, cancel: CancelToken, quality: str,
                progress: Callable[[float | None, str], None] | None = None,
                work_dir: Path | None = None) -> VideoReport:
    """Convert each source and copy it to <iPod>/Videos/<name>.mpg (verified; never overwrites)."""
    root = device.mount_point
    report = VideoReport()
    work = work_dir or Path(tempfile.mkdtemp(prefix="podbridge-video-"))
    work.mkdir(parents=True, exist_ok=True)
    n = len(sources)
    try:
        for index, src in enumerate(sources):
            if cancel.cancelled:
                report.cancelled = True
                break

            def say(fraction: float, text: str, index=index) -> None:
                if progress:
                    progress((index + fraction) / n, f"{index + 1}/{n} · {text}")

            try:
                size = src.stat().st_size
                fp = quick_fingerprint(src, size)
                rel = f"{VIDEO_DIR}/{sanitize_component(src.stem, 'Video')}.mpg"
                known = db.conn.execute(
                    "SELECT dest_rel FROM transfers WHERE device_uid=? AND destination=? AND fingerprint=?",
                    (device.uid, DEST, fp)).fetchall()
                if any(_safe_dest(root, r["dest_rel"]).is_file() for r in known):
                    report.already_present += 1
                    continue
                info = probe(src)
                if info is None:
                    raise ffmpeg.FFmpegError("no video stream (or ffprobe missing)")
                out = work / f"v{index}.mpg"
                say(0.0, f"{src.name} → MPEG")
                convert(src, out, info, quality, cancel, lambda f, s=src: say(f * 0.9, f"{s.name} → MPEG"))
                if not verify_output(out):
                    raise ffmpeg.FFmpegError("converted file failed the check")
                free = shutil.disk_usage(root).free
                need = out.stat().st_size
                if need + FREE_SPACE_BUFFER > free:
                    raise NotEnoughSpace(need, free)
                dest = _safe_dest(root, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = _unique_dest(dest)
                    rel = dest.relative_to(root.resolve()).as_posix()
                say(0.9, f"{src.name} → iPod")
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
            except NotEnoughSpace:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest
                log.exception("video %s failed", src)
                report.failed.append((src, str(exc) or type(exc).__name__))
    finally:
        if work_dir is None:
            shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(1.0, "")
    return report


# ---- what is on the iPod
@dataclass(frozen=True)
class DeviceVideo:
    rel: str
    size: int
    mtime: float


def list_device_videos(device: DeviceInfo) -> list[DeviceVideo]:
    folder = device.mount_point / VIDEO_DIR
    found = []
    try:
        for p in sorted(folder.rglob("*"), key=lambda p: p.name.lower()):
            if p.is_file() and p.suffix.lower() in DEVICE_VIDEO_EXTENSIONS | VIDEO_EXTENSIONS:
                st = p.stat()
                found.append(DeviceVideo(p.relative_to(device.mount_point).as_posix(), st.st_size, st.st_mtime))
    except OSError:
        pass
    return found


def delete_device_videos(device: DeviceInfo, rels: list[str], db: Database | None = None) -> tuple[int, list[str]]:
    """Delete the named files, only inside <iPod>/Videos. The caller has asked the user first."""
    root = device.mount_point.resolve()
    allowed = (root / VIDEO_DIR).resolve()
    deleted, errors = 0, []
    for rel in rels:
        try:
            path = root / rel
            if path.is_symlink() or path.suffix.lower() not in DEVICE_VIDEO_EXTENSIONS | VIDEO_EXTENSIONS:
                raise ValueError("not a video file")
            real = path.resolve()
            if not real.is_relative_to(allowed):
                raise ValueError("outside the Videos folder")
            real.unlink()
            deleted += 1
            if db is not None:
                with db.transaction() as conn:
                    conn.execute("DELETE FROM transfers WHERE device_uid=? AND destination=? AND dest_rel=?",
                                 (device.uid, DEST, rel))
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {exc}")
    return deleted, errors
