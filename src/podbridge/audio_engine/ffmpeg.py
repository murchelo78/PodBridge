"""Locate and run FFmpeg/FFprobe safely (argument lists only, never a shell)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from podbridge.core import paths
from podbridge.core.tasks import CancelToken

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class FFmpegMissing(RuntimeError):
    def __init__(self) -> None:
        super().__init__("FFmpeg not found")


class FFmpegError(RuntimeError):
    pass


def find_tool(name: str) -> str | None:
    """PATH first, then a copy placed next to PodBridge's data (%LOCALAPPDATA%\\PodBridge\\ffmpeg)."""
    found = shutil.which(name)
    if found:
        return found
    exe = name + (".exe" if sys.platform == "win32" else "")
    for folder in (paths.data_dir() / "ffmpeg", paths.data_dir() / "ffmpeg" / "bin"):
        candidate = folder / exe
        if candidate.is_file():
            return str(candidate)
    return None


def require(name: str = "ffmpeg") -> str:
    tool = find_tool(name)
    if tool is None:
        raise FFmpegMissing()
    return tool


def run(args: Sequence[str | os.PathLike[str]], cancel: CancelToken | None = None,
        timeout: float | None = None, *, with_stderr: bool = False) -> str | tuple[str, str]:
    """Run a command, polling for cancellation. Returns stdout (or (stdout, stderr)); raises FFmpegError."""
    proc = subprocess.Popen(
        [str(a) for a in args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, creationflags=_NO_WINDOW, text=True, encoding="utf-8", errors="replace",
    )
    started = time.monotonic()
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.cancelled:
                    proc.kill()
                    proc.communicate()
                    cancel.raise_if_cancelled()
                if timeout is not None and time.monotonic() - started > timeout:
                    proc.kill()
                    proc.communicate()
                    raise FFmpegError("timed out")
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        raise
    if proc.returncode != 0:
        tail = "\n".join((err or "").strip().splitlines()[-4:])
        raise FFmpegError(f"{Path(str(args[0])).name} exited with {proc.returncode}: {tail}")
    return (out, err or "") if with_stderr else out


def probe_duration(path: Path) -> float | None:
    ffprobe = find_tool("ffprobe")
    if ffprobe is None:
        return None
    try:
        out = run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                   "-of", "default=nw=1:nk=1", path])
        return float(out.strip())
    except (FFmpegError, ValueError):
        return None


def convert_to_flac(src: Path, dst: Path, cancel: CancelToken | None = None) -> None:
    """Lossless-container conversion for formats Rockbox cannot play (e.g. DSD): 16-bit/44.1 kHz FLAC.

    Never used on lossy sources."""
    ffmpeg = require()
    dst.parent.mkdir(parents=True, exist_ok=True)
    run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", src, "-map", "0:a:0", "-map_metadata", "0",
         "-af", "aresample=44100", "-sample_fmt", "s16", "-c:a", "flac", dst], cancel)


def convert_to_alac(src: Path, dst: Path, cancel: CancelToken | None = None, sample_rate: int | None = None) -> None:
    """Lossless conversion to ALAC in an .m4a container for the original Apple firmware (16-bit; tags are
    carried over, embedded pictures are dropped). ``sample_rate`` resamples (used for DSD and hi-res sources)."""
    ffmpeg = require()
    dst.parent.mkdir(parents=True, exist_ok=True)
    args: list[str | os.PathLike[str]] = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", src, "-vn",
                                          "-map", "0:a:0", "-map_metadata", "0"]
    if sample_rate:
        args += ["-af", f"aresample={int(sample_rate)}"]
    args += ["-sample_fmt", "s16p", "-c:a", "alac", dst]
    run(args, cancel)


def probe_audio(path: Path) -> tuple[int, int] | None:
    """(sample_rate, number of samples) of the first audio stream, or None when it cannot be read."""
    ffprobe = find_tool("ffprobe")
    if ffprobe is None:
        return None
    try:
        out = run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                   "stream=sample_rate,duration_ts", "-of", "default=nw=1", path])
        values = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        return int(values["sample_rate"]), int(values["duration_ts"])
    except (FFmpegError, KeyError, ValueError):
        return None
