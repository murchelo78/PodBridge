from datetime import date, datetime

from podbridge.statistics.playback import Play
from podbridge.wrapped.build import build_wrapped, longest_streak, years_with_plays


def _p(day, hour, rel, elapsed=200_000, length=200_000):
    return Play(datetime(2026, *day, hour), elapsed, length, rel)


def test_wrapped_numbers():
    plays = [
        _p((3, 1), 22, "Rockbox Music/Queen/Hits/01 - A.mp3"),
        _p((3, 2), 22, "Rockbox Music/Queen/Hits/01 - A.mp3"),
        _p((3, 3), 9, "Rockbox Music/Queen/Hits/02 - B.mp3"),
        _p((5, 9), 23, "Rockbox Music/Sade/Life/01 - C.mp3"),
        _p((5, 9), 23, "Rockbox Music/Sade/Life/01 - C.mp3", elapsed=5_000),  # skip
        Play(datetime(2025, 1, 1), 200_000, 200_000, "Rockbox Music/Old/Old/01 - X.mp3"),
    ]
    assert years_with_plays(plays) == [2026, 2025]
    w = build_wrapped(plays, 2026)
    assert w.plays == 4 and w.skips == 1 and w.distinct_tracks == 3 and w.distinct_artists == 2
    assert w.top_artists[0].name == "Queen" and w.top_tracks[0].plays == 2
    assert w.peak_hour == 22 and w.busiest_day == date(2026, 5, 9)
    assert w.longest_streak == 3 and w.longest_streak_end == date(2026, 3, 3)
    assert build_wrapped(plays, 2024) is None


def test_streak():
    assert longest_streak(set()) == (0, None)
    days = {date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 4), date(2026, 1, 5), date(2026, 1, 6)}
    assert longest_streak(days) == (3, date(2026, 1, 6))
