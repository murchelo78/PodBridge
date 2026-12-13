"""Listening statistics from the Rockbox playback log (``.rockbox/playback.log`` and ``playback_old.log``). Qt-free, read-only.

Each line is ``unix_time:elapsed_ms:length_ms:/<HDD0>/path`` (one line per track that was played, however short).
A play is *counted* when at least half the track (or 4 minutes) was heard - the usual scrobbling rule - otherwise it
is a skip. Timestamps are shown exactly as the iPod's clock recorded them (no time-zone guessing).
Status: Experimental (format checked on one real Rockbox 4.0 / iPod Video log).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo

LOG_NAMES = ("playback_old.log", "playback.log")  # oldest first
_ROOT_PREFIX = re.compile(r"^/<[^>]*>/")


@dataclass(frozen=True)
class Play:
    when: datetime  # as recorded by the device clock
    elapsed_ms: int
    length_ms: int
    rel: str  # POSIX path relative to the device root

    @property
    def counted(self) -> bool:
        if self.length_ms <= 0:
            return self.elapsed_ms >= 30_000
        return self.elapsed_ms * 2 >= self.length_ms or self.elapsed_ms >= 240_000


def parse_playback_log(text: str) -> list[Play]:
    """Parse log text; malformed lines are skipped."""
    plays: list[Play] = []
    for line in text.splitlines():
        parts = line.rstrip("\r\n").split(":", 3)
        if len(parts) != 4 or not parts[3].startswith("/"):
            continue
        try:
            ts, elapsed, length = int(parts[0]), int(parts[1]), int(parts[2])
            when = datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError, OSError):
            continue
        if elapsed < 0 or length < 0:
            continue
        plays.append(Play(when, elapsed, length, _ROOT_PREFIX.sub("", parts[3])))
    return plays


def read_device_plays(device: DeviceInfo) -> list[Play]:
    """All plays from the device's logs, oldest first. Missing logs give an empty list."""
    out: list[Play] = []
    for name in LOG_NAMES:
        path = device.mount_point / ".rockbox" / name
        try:
            if path.is_file() and path.stat().st_size < 64 * 1024 * 1024:
                out.extend(parse_playback_log(path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    out.sort(key=lambda p: p.when)
    return out


@dataclass(frozen=True)
class TrackInfo:
    title: str
    artist: str
    album: str


def guess_from_path(rel: str) -> TrackInfo:
    """Title/artist/album from the folder layout when no tags are known (Artist/Album/NN - Title.ext or Artist - Album/...)."""
    parts = rel.split("/")
    stem = parts[-1].rsplit(".", 1)[0]
    title = re.sub(r"^\d{1,3}\s*[-_. )]+\s*", "", stem).strip() or stem
    folders = parts[1:-1] if len(parts) > 1 else []  # parts[0] is the music root folder
    if len(folders) >= 2:
        return TrackInfo(title, folders[0], folders[-1])
    if folders:
        artist, sep, album = folders[0].partition(" - ")
        return TrackInfo(title, artist if sep else "", album if sep else folders[0])
    return TrackInfo(title, "", "")


@dataclass
class Row:
    name: str
    sub: str
    plays: int
    skips: int
    ms: int


@dataclass
class Stats:
    plays: int  # counted
    skips: int
    ms: int  # total listening time
    distinct_tracks: int
    first: datetime | None
    last: datetime | None
    active_days: int
    top_tracks: list[Row]
    top_artists: list[Row]
    top_albums: list[Row]
    by_hour: list[int]  # counted plays per hour of day
    by_weekday: list[int]  # Monday=0


def summarize(plays: list[Play], resolve: Callable[[str], TrackInfo | None] | None = None,
              days: int | None = None, limit: int = 10) -> Stats:
    """Aggregate plays. ``days`` keeps only the last N days counted back from the newest play."""
    if days is not None and plays:
        cutoff = max(p.when for p in plays) - timedelta(days=days)
        plays = [p for p in plays if p.when >= cutoff]
    info_cache: dict[str, TrackInfo] = {}

    def info(rel: str) -> TrackInfo:
        if rel not in info_cache:
            info_cache[rel] = (resolve(rel) if resolve else None) or guess_from_path(rel)
        return info_cache[rel]

    tracks: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # plays, skips, ms
    artists: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    albums: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    by_hour = [0] * 24
    by_weekday = [0] * 7
    for p in plays:
        i = info(p.rel)
        for agg, key in ((tracks, p.rel), (artists, i.artist or "?"), (albums, (i.album or "?", i.artist))):
            slot = agg[key]
            slot[0 if p.counted else 1] += 1
            slot[2] += p.elapsed_ms
        if p.counted:
            by_hour[p.when.hour] += 1
            by_weekday[p.when.weekday()] += 1

    def rows(agg, namer) -> list[Row]:
        ordered = sorted(agg.items(), key=lambda kv: (-kv[1][0], -kv[1][2]))
        return [Row(*namer(k), v[0], v[1], v[2]) for k, v in ordered[:limit] if v[0] > 0]

    return Stats(
        plays=sum(1 for p in plays if p.counted), skips=sum(1 for p in plays if not p.counted),
        ms=sum(p.elapsed_ms for p in plays), distinct_tracks=len({p.rel for p in plays if p.counted}),
        first=min((p.when for p in plays), default=None), last=max((p.when for p in plays), default=None),
        active_days=len({p.when.date() for p in plays}),
        top_tracks=rows(tracks, lambda rel: (info(rel).title, info(rel).artist)),
        top_artists=rows(artists, lambda a: (a, "")),
        top_albums=rows(albums, lambda k: (k[0], k[1])),
        by_hour=by_hour, by_weekday=by_weekday)
