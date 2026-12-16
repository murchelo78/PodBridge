"""Numbers for PodBridge Wrapped. Qt-free. Everything comes from the iPod's playback log; nothing leaves the computer.

Honesty: the log has no genre data and the timestamps are the iPod's own clock, so Wrapped shows only what the log
really contains (artists, tracks, albums, listening time, rhythm).  Status: Experimental.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from podbridge.statistics.playback import Play, Row, TrackInfo, guess_from_path, summarize


@dataclass
class Wrapped:
    year: int
    minutes: int
    plays: int
    skips: int
    distinct_tracks: int
    distinct_artists: int
    active_days: int
    top_artists: list[Row] = field(default_factory=list)
    top_tracks: list[Row] = field(default_factory=list)
    top_albums: list[Row] = field(default_factory=list)
    peak_hour: int | None = None
    peak_weekday: int | None = None  # Monday = 0
    busiest_day: date | None = None
    busiest_minutes: int = 0
    longest_streak: int = 0
    longest_streak_end: date | None = None


def years_with_plays(plays: list[Play]) -> list[int]:
    return sorted({p.when.year for p in plays if p.counted}, reverse=True)


def longest_streak(days: set[date]) -> tuple[int, date | None]:
    best, best_end, run, prev = 0, None, 0, None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        if run > best:
            best, best_end = run, d
        prev = d
    return best, best_end


def build_wrapped(plays: list[Play], year: int, resolve: Callable[[str], TrackInfo | None] | None = None,
                  limit: int = 5) -> Wrapped | None:
    """Wrapped for one calendar year, or None when nothing was played (counted) in it."""
    mine = [p for p in plays if p.when.year == year]
    if not any(p.counted for p in mine):
        return None
    stats = summarize(mine, resolve, None, limit=limit)
    per_day: dict[date, int] = {}
    for p in mine:
        per_day[p.when.date()] = per_day.get(p.when.date(), 0) + p.elapsed_ms
    busiest = max(per_day.items(), key=lambda kv: kv[1])
    streak, streak_end = longest_streak({p.when.date() for p in mine if p.counted})
    names = {((resolve(p.rel) if resolve else None) or guess_from_path(p.rel)).artist
             for p in mine if p.counted}
    distinct_artists = len({n for n in names if n})
    peak_hour: int | None = None
    peak_weekday: int | None = None  # Monday = 0
    busiest_day: date | None = None
    busiest_minutes: int = 0
    longest_streak: int = 0
    longest_streak_end: date | None = None


def years_with_plays(plays: list[Play]) -> list[int]:
    return sorted({p.when.year for p in plays if p.counted}, reverse=True)


def longest_streak(days: set[date]) -> tuple[int, date | None]:
    best, best_end, run, prev = 0, None, 0, None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        if run > best:
            best, best_end = run, d
        prev = d
    return best, best_end


def build_wrapped(plays: list[Play], year: int, resolve: Callable[[str], TrackInfo | None] | None = None,
                  limit: int = 5) -> Wrapped | None:
    """Wrapped for one calendar year, or None when nothing was played (counted) in it."""
    mine = [p for p in plays if p.when.year == year]
    if not any(p.counted for p in mine):
        return None
    stats = summarize(mine, resolve, None, limit=limit)
    per_day: dict[date, int] = {}
    for p in mine:
        per_day[p.when.date()] = per_day.get(p.when.date(), 0) + p.elapsed_ms
    busiest = max(per_day.items(), key=lambda kv: kv[1])
    streak, streak_end = longest_streak({p.when.date() for p in mine if p.counted})
    artists = {(resolve(p.rel) if resolve else None) for p in mine if p.counted}
    distinct_artists = len({a.artist for a in artists if a and a.artist}) or len(
        {r.name for r in stats.top_artists})
    peak_hour = max(range(24), key=lambda h: stats.by_hour[h]) if any(stats.by_hour) else None
    peak_day = max(range(7), key=lambda d: stats.by_weekday[d]) if any(stats.by_weekday) else None
    return Wrapped(year=year, minutes=stats.ms // 60000, plays=stats.plays, skips=stats.skips,
                   distinct_tracks=stats.distinct_tracks, distinct_artists=distinct_artists,
                   active_days=stats.active_days, top_artists=stats.top_artists, top_tracks=stats.top_tracks,
                   top_albums=stats.top_albums, peak_hour=peak_hour, peak_weekday=peak_day,
                   busiest_day=busiest[0], busiest_minutes=busiest[1] // 60000,
                   longest_streak=streak, longest_streak_end=streak_end)
