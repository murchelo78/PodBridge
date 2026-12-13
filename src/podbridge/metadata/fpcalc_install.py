"""Optional, user-initiated download of Chromaprint's ``fpcalc`` (Windows x64) for AcoustID lookups.

Nothing is downloaded unless the user asks. The release publishes no checksum list, so the SHA-256 of the exact
archive is pinned here (computed from the official v1.5.1 release asset); a different or damaged file is rejected.
Only ``fpcalc.exe`` is extracted, by member name.
"""

from __future__ import annotations

import hashlib
import shutil
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from podbridge.core.tasks import CancelToken

SOURCE_URL = ("https://github.com/acoustid/chromaprint/releases/download/v1.5.1/"
              "chromaprint-fpcalc-1.5.1-windows-x86_64.zip")
SHA256 = "36b478e16aa69f757f376645db0d436073a42c0097b6bb2677109e7835b59bbc"
APPROX_MB = 2
ProgressFn = Callable[[float, str], None]


class InstallError(RuntimeError):
    pass


def install_fpcalc(dest: Path, cancel: CancelToken, progress: ProgressFn | None = None, *,
                   url: str = SOURCE_URL, sha256: str = SHA256) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / "download.part"
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=30) as resp, open(tmp, "wb") as out:  # noqa: S310
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while chunk := resp.read(1024 * 64):
                cancel.raise_if_cancelled()
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total * 0.9, f"{done // 1024} / {total // 1024} KB")
        if digest.hexdigest() != sha256:
            raise InstallError("checksum mismatch - the download is not the expected file, nothing was installed")
        with zipfile.ZipFile(tmp) as zf:
            for info in zf.infolist():
                if not info.is_dir() and Path(info.filename).name.lower() == "fpcalc.exe":
                    target = dest / "fpcalc.exe"
                    part = dest / "fpcalc.exe.part"
                    with zf.open(info) as src, open(part, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    part.replace(target)
                    break
            else:
                raise InstallError("archive does not contain fpcalc.exe")
        if progress:
            progress(1.0, "OK")
        return dest
    finally:
        tmp.unlink(missing_ok=True)
