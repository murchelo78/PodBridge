import json

import mutagen
import pytest

from podbridge.core.tasks import CancelToken
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.library import scan_device_library
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.metadata import device_tags, enrich
from podbridge.metadata.musicbrainz import Candidate, MusicBrainz


@pytest.fixture
def rig(tmp_path, make_audio):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    make_audio(root / "Rockbox Music" / "Dire Straits - Brothers In Arms [DSF]" / "01 - So Far Away.mp3", "mp3",
               {"title": "So Far Away", "artist": "Dire Straits", "album": "Brothers In Arms [Mastering YMS V] (1985) DSF",
                "date": "2025", "track": "1"})
    return identify_device(root, simulated=True), tmp_path


def _cand(**kw):
    base = dict(title="So Far Away", artist="Dire Straits", album="Brothers in Arms", album_artist="Dire Straits",
                year=1985, track_no=1, score=100, recording_mbid="r", release_mbid="rel", source="musicbrainz")
    base.update(kw)
    return Candidate(**base)


def test_correction_proposes_changes_with_previous_values(rig):
    dev, _ = rig
    q = device_tags.build_queries(dev, scan_device_library(dev))[0]
    assert q.year == 2025 and q.album.startswith("Brothers In Arms [")
    s = enrich.build_correction(q, _cand())
    assert s.proposed == {"album": "Brothers in Arms", "album_artist": "Dire Straits", "year": 1985}
    assert s.previous["year"] == 2025 and s.accepted
    assert enrich.build_correction(q, _cand(score=90)).accepted is False  # low confidence starts unticked
    same = enrich.build_correction(enrich.TrackQuery(q.path, "x", "So Far Away", "Dire Straits", "Brothers in Arms",
                                                      "Dire Straits", 1985), _cand())
    assert same is None  # nothing differs


def test_apply_writes_verifies_and_can_revert(rig):
    dev, tmp = rig
    q = device_tags.build_queries(dev, scan_device_library(dev))[0]
    s = enrich.build_correction(q, _cand())
    done, errors, backup = device_tags.apply_corrections(dev, [s], tmp / "bak", CancelToken())
    assert done == 1 and not errors and backup.is_file()
    easy = mutagen.File(q.path, easy=True)
    assert easy["album"] == ["Brothers in Arms"] and easy["date"] == ["1985"] and easy["title"] == ["So Far Away"]
    assert not list(dev.mount_point.rglob("*.part"))
    data = json.loads(backup.read_text(encoding="utf-8"))
    assert data["edits"][0]["previous"]["date"] == "2025"
    n, errs = device_tags.revert(dev, backup)
    assert n == 1 and not errs and mutagen.File(q.path, easy=True)["date"] == ["2025"]


def test_unticked_and_foreign_paths_are_not_written(rig, tmp_path):
    dev, tmp = rig
    q = device_tags.build_queries(dev, scan_device_library(dev))[0]
    s = enrich.build_correction(q, _cand())
    s.accepted = False
    assert device_tags.apply_corrections(dev, [s], tmp / "bak")[0] == 0
    outside = tmp_path / "x.mp3"
    outside.write_bytes(b"x")
    s2 = enrich.build_correction(enrich.TrackQuery(outside, "o", "So Far Away", "Dire Straits", None, None, None), _cand())
    done, errors, _ = device_tags.apply_corrections(dev, [s2], tmp / "bak")
    assert done == 0 and errors


def test_run_enrichment_correct_mode(rig):
    dev, _ = rig
    queries = device_tags.build_queries(dev, scan_device_library(dev))

    class FakeMB:
        def search_recordings(self, title, artist=None, album=None, limit=25):
            return [_cand(year=2025, group_mbid="g"), _cand(year=1985, group_mbid="g")]

        def first_release_year(self, g):
            return 1985

    out, notes = enrich.run_enrichment(queries, FakeMB(), None, CancelToken(), correct=True)
    assert len(out) == 1 and out[0].proposed["year"] == 1985 and out[0].previous["year"] == 2025
    # without correct mode nothing is proposed: album/year already present
    assert enrich.run_enrichment(queries, FakeMB(), None, CancelToken())[0] == []


def test_cue_fills_missing_tags_offline(tmp_path, make_audio):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    folder = root / "Rockbox Music" / "Some Disc"
    make_audio(folder / "01 - a.mp3", "mp3", {"track": "1"})
    make_audio(folder / "02 - b.mp3", "mp3", {"title": "Keep Me", "artist": "X", "album": "Y", "track": "2"})
    (folder / "disc.cue").write_text(
        'PERFORMER "Cue Band"\nTITLE "Cue Album"\nREM DATE 1999\nREM GENRE Rock\n'
        'FILE "01 - a.mp3" MP3\n  TRACK 01 AUDIO\n    TITLE "First Song"\n    INDEX 01 00:00:00\n'
        'FILE "02 - b.mp3" MP3\n  TRACK 02 AUDIO\n    TITLE "Second Song"\n    PERFORMER "Guest"\n    INDEX 01 00:00:00\n',
        encoding="utf-8")
    dev = identify_device(root, simulated=True)
    queries = device_tags.build_queries(dev, scan_device_library(dev))
    out = device_tags.add_cue_suggestions(dev, queries, [])
    by_name = {s.query.path.name: s for s in out}
    first = by_name["01 - a.mp3"]
    assert first.candidate.source == "cue"
    assert first.proposed["title"] == "First Song" and first.proposed["artist"] == "Cue Band"
    assert first.proposed["album"] == "Cue Album" and first.proposed["year"] == 1999
    second = by_name.get("02 - b.mp3")
    assert second is None or "title" not in second.proposed  # existing tags are never replaced from a CUE


def test_correction_does_not_swap_versions_or_editions():
    from pathlib import Path
    from podbridge.metadata.enrich import Candidate, TrackQuery, build_correction

    def q(**kw):
        base = dict(path=Path("x.flac"), fingerprint="x", title=None, artist="Captain Hollywood Project", album="Love Is Not Sex",
                    album_artist=None, year=1993)
        base.update(kw)
        return TrackQuery(**base)

    def c(**kw):
        return _cand(**{**dict(title="Only With You (Magic remix)", artist="Captain Hollywood Project",
                               album="Love Is Not Sex (Special Edition)", album_artist="Captain Hollywood Project",
                               year=2009), **kw})

    assert build_correction(q(title="Only With You (Video Mix)"), c()) is None
    assert build_correction(q(title="More And More (Single Version)"), c(title="Impossible")) is None
    s = build_correction(q(title="Only With You"), c(title="Only With You"))
    assert s is None or ("album" not in s.proposed and "year" not in s.proposed)
    fix = build_correction(q(title="only with you", album="love is not sex", year=1990),
                           c(title="Only With You", album="Love Is Not Sex", year=1993))
    assert fix and fix.proposed["year"] == 1993 and "title" not in fix.proposed and fix.previous == {"year": 1990}
