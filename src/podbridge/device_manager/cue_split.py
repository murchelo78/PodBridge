"""Split a whole-album image (one big audio file + a .cue sheet) on the iPod into real tracks. Qt-free.

Flow: find candidates -> cut with FFmpeg on the computer (lossless FLAC re-encode, tags from the sheet) -> check the
pieces -> copy them next to the image through a temporary name with read-back verification -> only then, on a
separate explicit step, remove the original image and its .cue. Nothing is overwritten; if anything fails the
tracks already copied are removed again. Status: Experimental.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import mutagen

from podbridge.audio_engine import ffmpeg
from podbridge.audio_engine.cue import CueSheet, parse_cue, split_cue
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.cleanup import delete_files
from podbridge.device_manager.library import music_roots
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.scanner import AUDIO_EXTENSIONS
from podbridge.transfer_queue.rockbox import FREE_SPACE_BUFFER, _copy_verified

log = logging.getLogger(__name__)


class NotEnoughSpace(Exception):
    def __init__(self, need: int, free: int) -> None:
        super().__init__(f"need {need} bytes, {free} free")
        self.need, self.free = need, free


@dataclass
class ImageAlbum:
    folder: str  # iPod-relative folder
    audio_rel: str
    cue_rel: str
    sheet: CueSheet
    size: int

    @property
    def title(self) -> str:
        who = self.sheet.performer or ""
        return f"{who} - {self.sheet.title}" if who and self.sheet.title else (self.sheet.title or self.folder)


@dataclass
class SplitResult:
    image: ImageAlbum
    created: list[tuple[str, int]]  # (iPod-relative path, size)


def _audio_for(sheet: CueSheet, folder: Path) -> Path | None:
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS]
    if sheet.audio_file:
        wanted = Path(sheet.audio_file.replace("\\", "/")).name.casefold()
        for p in files:
            if p.name.casefold() == wanted:
                return p
    return files[0] if len(files) == 1 else None


def find_images(device: DeviceInfo, cancel: CancelToken | None = None) -> list[ImageAlbum]:
    """Albums stored as one image file + CUE (and nothing else audio in the folder)."""
    out: list[ImageAlbum] = []
    mount = device.mount_point
    for root in music_roots(device):
        for dirpath, _dirs, files in os.walk(root):
            if cancel:
                cancel.raise_if_cancelled()
            cues = [f for f in files if f.lower().endswith(".cue")]
            if not cues:
                continue
            folder = Path(dirpath)
            audio_files = [f for f in files if Path(f).suffix.lower() in AUDIO_EXTENSIONS]
            if len(audio_files) != 1:
                continue  # already split (or something unusual): leave it alone
            for name in sorted(cues):
                try:
                    sheet = parse_cue(folder / name)
                except (OSError, ValueError):
                    continue
                if not sheet.is_single_image:
                    continue
                audio = _audio_for(sheet, folder)
                if audio is None:
                    continue
                out.append(ImageAlbum(folder.relative_to(mount).as_posix(), audio.relative_to(mount).as_posix(),
                                      (folder / name).relative_to(mount).as_posix(), sheet, audio.stat().st_size))
                break
    return sorted(out, key=lambda i: i.folder.casefold())


def split_image(device: DeviceInfo, image: ImageAlbum, cancel: CancelToken,
                progress=None, work_dir: Path | None = None) -> SplitResult:
    """Cut one image into tracks and put them on the iPod beside the image. The image is left untouched."""
    mount = device.mount_point
    folder = mount / image.folder
    audio = mount / image.audio_rel
    tmp = Path(tempfile.mkdtemp(prefix="podbridge-cue-", dir=work_dir))
    copied: list[Path] = []
    try:
        def cut_progress(n: int, total: int, title: str) -> None:
            if progress:
                progress(n / (total * 2), title)

        pieces = split_cue(image.sheet, audio, tmp, cancel, cut_progress)
        _verify_pieces(image, audio, pieces)
        targets = [folder / p.name for p in pieces]
        clash = [t.name for t in targets if t.exists() or any(o.name.casefold() == t.name.casefold()
                                                            for o in folder.iterdir())]
        if clash:
            raise FileExistsError(f"already exists on the iPod: {clash[0]}")
        need = sum(p.stat().st_size for p in pieces)
        free = shutil.disk_usage(mount).free
        if free < need + FREE_SPACE_BUFFER:
            raise NotEnoughSpace(need, free)
        for n, (piece, target) in enumerate(zip(pieces, targets, strict=True), 1):
            if progress:
                progress(0.5 + n / (len(pieces) * 2), target.name)
            _copy_verified(piece, target, cancel, lambda _b: None)
            copied.append(target)
        return SplitResult(image, [(t.relative_to(mount).as_posix(), t.stat().st_size) for t in copied])
    except BaseException:
        for t in copied:  # roll back: remove the tracks we added, keep the original image
            t.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _verify_pieces(image: ImageAlbum, audio: Path, pieces: list[Path]) -> None:
    if len(pieces) != len(image.sheet.tracks):
        raise ValueError("unexpected number of tracks produced")
    total = 0.0
    for p in pieces:
        info = mutagen.File(p)
        length = float(info.info.length) if info is not None and info.info is not None else 0.0
        if length <= 0:
            raise ValueError(f"empty track produced: {p.name}")
        total += length
    source = ffmpeg.probe_duration(audio)
    if source and abs(total - source) > 3.0:
        raise ValueError(f"the tracks add up to {total:.1f} s but the image is {source:.1f} s")


def remove_original(device: DeviceInfo, result: SplitResult, db: Database | None) -> list[str]:
    """Delete the image file and its .cue after checking that every created track is still there. Returns errors."""
    mount = device.mount_point
    for rel, size in result.created:
        p = mount / rel
        if not p.is_file() or p.stat().st_size != size:
            return [f"{rel}: missing or changed, the original was not removed"]
    _deleted, errors = delete_files(device, [result.image.audio_rel], db)
    cue = mount / result.image.cue_rel
    try:
        if not errors and cue.is_file() and cue.suffix.lower() == ".cue":
            cue.unlink()
    except OSError as exc:
        errors.append(f"{result.image.cue_rel}: {exc}")
    return errors
