"""Optional, user-initiated download of an LGPL FFmpeg build (Windows x64) into PodBridge's data folder.

Nothing is downloaded unless the user asks for it. The archive is verified against the SHA-256 list
published next to it (this detects a damaged download; it does not prove who built it). Only
``ffmpeg.exe``, ``ffprobe.exe`` and the licence text are extracted, by member name, so archive paths
can never write outside the target folder.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from podbridge.core.tasks import CancelToken

log = logging.getLogger(__name__)

BASE = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
ARCHIVE = "ffmpeg-master-latest-win64-lgpl.zip"
SOURCE_URL = BASE + ARCHIVE
SUMS_URL = BASE + "checksums.sha256"
APPROX_MB = 180
_WANTED = {"ffmpeg.exe", "ffprobe.exe", "license.txt"}
ProgressFn = Callable[[float, str], None]


class InstallError(RuntimeError):
    pass


def _expected_sha(sums_url: str, archive_name: str) -> str:
    with urllib.request.urlopen(sums_url, timeout=30) as resp:  # noqa: S310 (https URL constant)
        for line in resp.read().decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("*") == archive_name:
                return parts[0].lower()
    raise InstallError(f"no checksum published for {archive_name}")


def install_ffmpeg(dest: Path, cancel: CancelToken, progress: ProgressFn | None = None, *,
                   zip_url: str = SOURCE_URL, sums_url: str = SUMS_URL) -> Path:
    """Download, verify and unpack FFmpeg into ``dest`` (created). Returns ``dest``."""
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / "download.part"
    try:
        expected = _expected_sha(sums_url, zip_url.rsplit("/", 1)[-1])
        digest = hashlib.sha256()
        with urllib.request.urlopen(zip_url, timeout=30) as resp, open(tmp, "wb") as out:  # noqa: S310
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while chunk := resp.read(1024 * 256):
                cancel.raise_if_cancelled()
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total * 0.95, f"{done // 2**20} / {total // 2**20} MB")
        if digest.hexdigest() != expected:
            raise InstallError("checksum mismatch - the download is damaged, nothing was installed")
        with zipfile.ZipFile(tmp) as zf:
            found = 0
            for info in zf.infolist():
                name = Path(info.filename).name
                if info.is_dir() or name.lower() not in _WANTED:
                    continue
                cancel.raise_if_cancelled()
                target = dest / name
                part = target.with_name(name + ".part")
                with zf.open(info) as src, open(part, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                part.replace(target)
                found += name.lower() in ("ffmpeg.exe", "ffprobe.exe")
            if found < 2:
                raise InstallError("archive does not contain ffmpeg.exe and ffprobe.exe")
        if progress:
            progress(1.0, "OK")
        return dest
    finally:
        tmp.unlink(missing_ok=True)
