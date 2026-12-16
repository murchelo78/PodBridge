from datetime import datetime

from podbridge.statistics.playback import guess_from_path, parse_playback_log, summarize

LOG = (
    "1796437633:183530:183623:/<HDD0>/Rockbox Music/Artist A/Album X/02 - Song One.flac\n"
    "1796437700:10000:200000:/<HDD0>/Rockbox Music/Artist A/Album X/03 - Song Two.flac\n"   # skipped (5%)
    "1796437900:100000:200000:/<HDD0>/Rockbox Music/Artist A/Album X/03 - Song Two.flac\n"  # counted (50%)
    "1796524000:250000:900000:/<HDD0>/Rockbox Music/Band B - Live/01 - A: B.flac\n"          # counted (>4 min), ':' in name
    "garbage line\n"
    "x:1:2:/<HDD0>/y\n"
    "1796437633:-5:10:/<HDD0>/neg.flac\n"
)


def test_parse_and_counting():
    plays = parse_playback_log(LOG)
    assert len(plays) == 4
    assert plays[0].rel == "Rockbox Music/Artist A/Album X/02 - Song One.flac"
    assert plays[3].rel.endswith("01 - A: B.flac")
    assert [p.counted for p in plays] == [True, False, True, True]


def test_summary_and_period():
    plays = parse_playback_log(LOG)
    s = summarize(plays)
    assert (s.plays, s.skips, s.distinct_tracks) == (3, 1, 3)
    assert s.top_artists[0].name == "Artist A" and s.top_artists[0].plays == 2
    assert len(s.top_tracks) == 3 and s.top_tracks[0].plays == 1
    assert sum(s.by_hour) == 3 and sum(s.by_weekday) == 3
    only_last = summarize(plays, days=0)  # nothing older than the newest play is kept
    assert only_last.plays == 1
    assert summarize([]).plays == 0 and summarize([]).first is None


def test_guess_from_path_layouts():
    a = guess_from_path("Rockbox Music/Dire Straits/Brothers in Arms/01 - So Far Away.flac")
    assert (a.title, a.artist, a.album) == ("So Far Away", "Dire Straits", "Brothers in Arms")
    b = guess_from_path("Rockbox Music/PRO8L3M - Art Brut 1 (2014)/02 - Stówa.flac")
    assert (b.artist, b.album) == ("PRO8L3M", "Art Brut 1 (2014)")
    c = guess_from_path("Rockbox Music/Loose.flac")
    assert c.title == "Loose" and c.artist == ""
