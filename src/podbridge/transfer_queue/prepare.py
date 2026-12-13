"""Compute per-file tag patches (ReplayGain) for a transfer plan. Qt-free; sources are only read."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.music_library.repository import quick_fingerprint
from podbridge.replaygain.analyze import Loudness, analyze_track, combine_album, format_gain, format_peak
from podbridge.tagging.writer import can_write, has_replaygain
from podbridge.transfer_queue.rockbox import TransferPlan

log = logging.getLogger(__name__)


@dataclass
class PrepareResult:
    patches: dict[Path, dict[str, str]] = field(default_factory=dict)
    analyzed: int = 0
    skipped_existing: int = 0
    skipped_format: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)


def _loudness(db: Database, path: Path, size: int, cancel: CancelToken) -> Loudness:
    fp = quick_fingerprint(path, size)
    row = db.conn.execute("SELECT lufs, true_peak_db FROM loudness WHERE fingerprint=?", (fp,)).fetchone()
    if row is not None:
        return Loudness(row["lufs"], row["true_peak_db"])
    result = analyze_track(path, cancel)
    with db.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO loudness VALUES (?,?,?,?)",
                     (fp, result.lufs, result.true_peak_db, time.time()))
    return result


def compute_replaygain(plan: TransferPlan, db: Database, cancel: CancelToken,
                       progress: Callable[[int, int], None] | None = None) -> PrepareResult:
    """Track + album gain for every plan file that can carry tags and has none yet."""
    out = PrepareResult()
    if ffmpeg.find_tool("ffmpeg") is None:
        return out
    albums: dict[str, list[tuple[Path, Loudness, float]]] = defaultdict(list)
    todo = []
    for item in plan.files:
        t = item.track
        dest_ext = ".flac" if item.convert else t.path.suffix.lower()
        if not (item.convert or can_write(t.path)) or dest_ext not in {".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".mp4"}:
            out.skipped_format += 1
        elif not item.convert and has_replaygain(t.path):
            out.skipped_existing += 1
        else:
            todo.append(item)
    for n, item in enumerate(todo, 1):
        cancel.raise_if_cancelled()
        if progress:
            progress(n, len(todo))
        t = item.track
        try:
            loud = _loudness(db, t.path, t.size, cancel)
        except ffmpeg.FFmpegError as exc:
            out.failed.append((t.path, str(exc)))
            continue
        out.analyzed += 1
        folder = item.dest_rel.rpartition("/")[0]
        albums[folder].append((t.path, loud, t.duration_s or 0.0))
        out.patches.setdefault(t.path, {}).update(
            replaygain_track_gain=format_gain(loud.gain_db), replaygain_track_peak=format_peak(loud.peak_linear))
    for tracks in albums.values():
        album = combine_album([(l, d) for _p, l, d in tracks])
        for path, _l, _d in tracks:
            out.patches[path].update(
                replaygain_album_gain=format_gain(album.gain_db), replaygain_album_peak=format_peak(album.peak_linear))
    return out
