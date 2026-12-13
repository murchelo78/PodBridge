import pytest

from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.database.db import Database
from podbridge.music_library.repository import LibraryRepository, quick_fingerprint
from podbridge.music_library.scanner import (
    classify_video, parse_int_pair, parse_year, scan_paths, read_playlist,
)


def test_parse_helpers():
    assert parse_int_pair("3/12") == (3, 12)
    assert parse_int_pair("7") == (7, None)
    assert parse_int_pair("x") == (None, None)
    assert parse_int_pair("0/0") == (None, None)
    assert parse_year("2004-05-01") == 2004
    assert parse_year("n/a") is None


def test_video_classification(tmp_path):
    ep = classify_video(tmp_path / "Some.Show.S02E05.720p.mkv", 1)
    assert (ep.kind, ep.series, ep.season, ep.episode) == ("tv_episode", "Some Show", 2, 5)
    mv = classify_video(tmp_path / "Great Movie (1999).avi", 1)
    assert (mv.kind, mv.title, mv.year) == ("movie", "Great Movie", 1999)


def test_scan_albums_and_tags(tmp_path, make_audio):
    root = tmp_path / "music"
    for n in (1, 2):
        make_audio(root / "Artist A" / "Album One" / f"0{n} Song {n}.mp3", "mp3",
                   {"title": f"Song {n}", "artist": "Artist A", "album": "Album One",
                    "track": f"{n}/2", "date": "2001", "genre": "Rock"})
    (root / "Artist A" / "Album One" / "cover.jpg").write_bytes(b"\xff\xd8\xff")
    # tagless file: everything must be inferred from the path
    make_audio(root / "Band" / "Old Record" / "03 - Mystery.flac", "flac", {})
    (root / "notes.txt").write_text("hi")
    (root / "broken.mp3").write_bytes(b"not audio at all")

    result = scan_paths([root])
    assert len(result.tracks) == 3
    assert len(result.errors) == 1 and result.errors[0].path.name == "broken.mp3"
    assert result.other_files == 2 + 0  # notes.txt and cover.jpg
    by_title = {t.title: t for t in result.tracks}
    s1 = by_title["Song 1"]
    assert (s1.artist, s1.album, s1.track_no, s1.track_total, s1.year, s1.genre) == (
        "Artist A", "Album One", 1, 2, 2001, "Rock")
    assert s1.codec == "mp3" and not s1.lossless and s1.inferred == set()
    assert s1.folder_artwork is not None and s1.folder_artwork.name == "cover.jpg"
    myst = by_title["Mystery"]
    assert myst.codec == "flac" and myst.lossless
    assert myst.album == "Old Record" and myst.artist == "Band" and myst.track_no == 3
    assert {"title", "album", "artist", "track_no"} <= myst.inferred
    assert len(result.albums) == 2
    one = next(a for a in result.albums if a.album == "Album One")
    assert [t.track_no for t in one.tracks] == [1, 2] and not one.compilation


def test_alac_detected_as_lossless(tmp_path, make_audio):
    f = make_audio(tmp_path / "a.m4a", "m4a-alac", {"title": "T", "artist": "A", "album": "B"})
    result = scan_paths([f])
    assert result.tracks[0].codec == "alac" and result.tracks[0].lossless


def test_compilation_and_multidisc(tmp_path, make_audio):
    root = tmp_path / "Now 99"
    for disc in (1, 2):
        for n, artist in ((1, "X"), (2, "Y")):
            make_audio(root / f"CD{disc}" / f"{n}.mp3", "mp3",
                       {"title": f"t{disc}{n}", "artist": artist, "album": "Now 99",
                        "track": str(n), "disc": f"{disc}/2"})
    albums = scan_paths([root]).albums
    assert len(albums) == 1
    a = albums[0]
    assert a.compilation and a.album_artist == "Various Artists" and a.disc_count == 2
    assert [(t.disc_no, t.track_no) for t in a.tracks] == [(1, 1), (1, 2), (2, 1), (2, 2)]


def test_scan_cancel(tmp_path, make_audio):
    for i in range(3):
        make_audio(tmp_path / f"{i}.mp3", "mp3", {})
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        scan_paths([tmp_path], cancel=token)


def test_scan_does_not_modify_sources(tmp_path, make_audio):
    f = make_audio(tmp_path / "a.mp3", "mp3", {"title": "x"})
    before = (f.stat().st_mtime_ns, f.read_bytes())
    scan_paths([tmp_path])
    assert (f.stat().st_mtime_ns, f.read_bytes()) == before


def test_duplicate_paths_counted_once(tmp_path, make_audio):
    f = make_audio(tmp_path / "a.mp3", "mp3", {"title": "x"})
    assert len(scan_paths([f, f, tmp_path]).tracks) == 1


def test_playlist(tmp_path, make_audio):
    make_audio(tmp_path / "a.mp3", "mp3", {})
    pl = tmp_path / "list.m3u"
    pl.write_text("#EXTM3U\na.mp3\nmissing.mp3\n")
    p = read_playlist(pl)
    assert len(p.entries) == 1 and p.missing == 1


def test_repository_import_is_incremental(tmp_path, make_audio):
    f = make_audio(tmp_path / "a.mp3", "mp3", {"title": "x", "artist": "y", "album": "z"})
    repo = LibraryRepository(Database(tmp_path / "lib.db"))
    result = scan_paths([tmp_path])
    s1 = repo.import_tracks(result.tracks)
    assert (s1.added, s1.updated, s1.unchanged) == (1, 0, 0)
    s2 = repo.import_tracks(scan_paths([tmp_path]).tracks)
    assert (s2.added, s2.updated, s2.unchanged) == (0, 0, 1)
    f.unlink()
    assert repo.missing_files() == [str(f)]
    assert repo.count() == 1


def test_quick_fingerprint_changes_with_content(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"x" * 300_000)
    b.write_bytes(b"x" * 299_999 + b"y")
    assert quick_fingerprint(a) != quick_fingerprint(b)
    assert quick_fingerprint(a) == quick_fingerprint(a)
