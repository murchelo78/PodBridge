import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from podbridge.device_manager.library import scan_device_library
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.device_manager.identify import identify_device
from podbridge.playlists import device_playlists as dp


@pytest.fixture
def dev(tmp_path, make_audio):
    root = create_simulated_ipod(tmp_path / "ipod", model_number="xA450", rockbox_version="3.15")
    for i in (1, 2):
        make_audio(root / "Rockbox Music" / "Art" / "Alb" / f"{i:02d} - S{i}.mp3", "mp3",
                   {"title": f"S{i}", "artist": "Art", "album": "Alb", "track": str(i)})
    make_audio(root / "Video" / "x.mp3", "mp3", {"title": "skip"})
    return identify_device(root, simulated=True)


def test_scan_lists_music_only(dev):
    tracks = scan_device_library(dev, None, lambda n: None)
    assert [t.title for t in tracks] == ["S1", "S2"]
    assert tracks[0].rel == "Rockbox Music/Art/Alb/01 - S1.mp3"


def test_playlist_roundtrip_and_backup(dev, tmp_path):
    tracks = scan_device_library(dev, None, lambda n: None)
    bak = tmp_path / "bak"
    pl, added = dp.append_tracks(dev, "Mix", tracks[:1], bak)
    assert added == 1 and pl.path.exists()
    pl, added = dp.append_tracks(dev, "Mix", tracks, bak)
    assert added == 1
    items = dp.read_playlist(dev, pl)
    assert [i.rel for i in items] == [t.rel for t in tracks] and all(i.exists for i in items)
    assert list(bak.iterdir())  # old version backed up
    with pytest.raises(FileExistsError):
        dp.write_playlist(dev, "Mix", [])
    assert [p.name for p in dp.list_playlists(dev)] == ["Mix"]
    dp.delete_playlist(pl, bak)
    assert not pl.path.exists() and dp.list_playlists(dev) == []


def test_read_foreign_playlist(dev):
    d = dev.mount_point / "Playlists"
    d.mkdir(exist_ok=True)
    (d / "old.m3u8").write_bytes("#EXTM3U\r\n/Rockbox Music\\Art\\Alb\\01 - S1.mp3\r\n/../../evil.mp3\r\n".encode("cp1250"))
    items = dp.read_playlist(dev, dp.list_playlists(dev)[0])
    assert len(items) == 1 and items[0].exists and items[0].rel == "Rockbox Music/Art/Alb/01 - S1.mp3"


def test_pages_offscreen(dev):
    from PySide6.QtWidgets import QApplication
    from podbridge.app import build_context
    from podbridge.ui.main import build_window
    app = QApplication.instance() or QApplication([])
    ctx = build_context([dev.mount_point], console_log=False) if False else None
    from podbridge.device_manager.providers import create_simulated_ipod as c
    ctx = build_context([dev.mount_point], console_log=False)
    win, controller = build_window(ctx)
    win.show()
    controller.start()
    try:
        def pump(cond, t=30):
            end = time.time() + t
            while time.time() < end:
                app.processEvents()
                if cond():
                    return True
                time.sleep(0.01)
            return False
        assert pump(lambda: controller.active_device() is not None)
        uid = controller.active_device().uid
        controller.scan_device_library()
        assert pump(lambda: controller.device_tracks(uid) is not None)
        from podbridge.ui.pages.device_library_page import DeviceLibraryPage
        from podbridge.ui.pages.playlists_page import PlaylistsPage
        lib, pls = DeviceLibraryPage(controller), PlaylistsPage(controller)
        lib._set_view("files")
        assert lib.model.rowCount() == 2
        lib._set_view("albums")
        assert lib.group_list.count() == 1 and lib.detail_model.rowCount() == 2
        assert lib.selected_tracks()[0].title == "S1"  # nothing highlighted: whole album
        lib._set_view("artists")
        assert lib.group_list.count() == 1 and lib.detail_title.text() == "Art"
        lib._set_view("albums")
        lib.search.setText("zzz")
        assert lib.group_list.item(0).isHidden()
        lib.search.setText("")
        lib._set_view("files")
        lib.choose_playlist = lambda existing: "Road"
        lib.table.selectAll()
        lib._add_to_playlist()
        assert pump(lambda: pls.list.count() == 1)
        assert pls.table.rowCount() == 2
        pls.table.selectRow(0)
        pls._move(1)
        assert pls.table.item(0, 2).text().endswith("02 - S2.mp3")
        pls.table.selectRow(0)
        pls._remove()
        assert pls.table.rowCount() == 1
        pls.pick_tracks = lambda tracks: [tracks[0].rel]
        pls._add_tracks()
        assert pls.table.rowCount() == 2
        pls.ask_name = lambda: "Empty"
        pls._new()
        assert pls.list.count() == 2
        pls.confirm_delete = lambda n: True
        pls._delete()
        assert pls.list.count() == 1
    finally:
        controller.stop()
        win.close()
        ctx.close()


def test_write_uses_writable_fd_for_fsync(dev, monkeypatch):
    """Windows rejects fsync on a read-only fd (EBADF); make sure we never do that."""
    import os as _os
    # emulate: fsync must be given an fd opened for writing
    modes = []
    orig_open = type(dev.mount_point).open
    def spy(self, mode="r", *a, **k):
        modes.append(mode)
        return orig_open(self, mode, *a, **k)
    monkeypatch.setattr(type(dev.mount_point), "open", spy)
    dp.write_playlist(dev, "W", [])
    assert modes and all("+" in m or "w" in m or "a" in m for m in modes)


def test_remove_from_library_keeps_files(tmp_path, make_audio):
    from podbridge.app import build_context
    from podbridge.music_library.scanner import scan_paths
    f = make_audio(tmp_path / "in" / "a.mp3", "mp3", {"title": "A", "artist": "X"})
    make_audio(tmp_path / "in" / "b.mp3", "mp3", {"title": "B", "artist": "X"})
    ctx = build_context([], console_log=False)
    try:
        res = scan_paths([tmp_path / "in"])
        ctx.library.import_tracks(res.tracks)
        rows = ctx.library.all_tracks()
        assert len(rows) == 2
        assert ctx.library.remove_tracks([rows[0].id]) == 1
        assert len(ctx.library.all_tracks()) == 1
        assert (tmp_path / "in" / "a.mp3").exists() and (tmp_path / "in" / "b.mp3").exists()
    finally:
        ctx.close()


def test_browse_pages(tmp_path, make_audio):
    from PySide6.QtWidgets import QApplication
    from podbridge.app import build_context
    from podbridge.ui.main import build_window
    from podbridge.ui.pages.browse_page import BrowsePage
    app = QApplication.instance() or QApplication([])
    for a, al, n in (("Aa", "One", 1), ("Aa", "One", 2), ("Bb", "Two", 1)):
        make_audio(tmp_path / "in" / a / al / f"{n}.mp3", "mp3", {"title": f"T{n}", "artist": a, "album": al, "track": str(n)})
    ctx = build_context([], console_log=False)
    win, controller = build_window(ctx)
    try:
        from podbridge.music_library.scanner import scan_paths
        ctx.library.import_tracks(scan_paths([tmp_path / "in"]).tracks)
        albums, artists = BrowsePage(controller, "albums"), BrowsePage(controller, "artists")
        assert albums.list.count() == 2 and artists.list.count() == 2
        assert albums.table.rowCount() == 2 and albums.list.item(0).text().startswith("One")
        assert not albums.send_btn.isEnabled()  # no iPod connected
        albums.confirm_remove = lambda n: True
        albums._remove()
        assert albums.list.count() == 1 and artists.list.count() == 1
    finally:
        win.close()
        ctx.close()


def test_unreadable_file_still_listed(dev):
    bad = dev.mount_point / "Rockbox Music" / "Art" / "Alb" / "03 - Broken.mp3"
    bad.write_bytes(b"not really audio" * 10)
    tracks = scan_device_library(dev, None, lambda n: None)
    broken = [t for t in tracks if t.rel.endswith("03 - Broken.mp3")]
    assert len(broken) == 1 and broken[0].artist == "Art" and broken[0].album == "Alb"


def test_ranking_prefers_studio_album_over_live():
    from podbridge.metadata.musicbrainz import parse_recordings
    data = {"recordings": [
        {"id": "r1", "title": "Song", "score": 100, "artist-credit": [{"name": "Band"}],
         "releases": [{"id": "live", "title": "1991: Live", "status": "Bootleg", "date": "1991-01-01",
                       "release-group": {"primary-type": "Album", "secondary-types": ["Live"]}}]},
        {"id": "r2", "title": "Song", "score": 100, "artist-credit": [{"name": "Band"}],
         "releases": [{"id": "studio", "title": "Studio", "status": "Official", "date": "1992-01-01",
                       "release-group": {"primary-type": "Album"}}]}]}
    cands = parse_recordings(data)
    from podbridge.metadata.enrich import TrackQuery, _pick
    from pathlib import Path
    best = _pick(TrackQuery(Path("x"), "f", "Song", "Band"), cands)
    assert best.album == "Studio"


def test_musicbrainz_retries_on_503():
    import io
    import urllib.error
    from podbridge.metadata.musicbrainz import MusicBrainz
    calls = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"recordings": []}'

    def opener(req):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO())
        return Resp()

    sleeps = []
    mb = MusicBrainz(opener=opener, min_interval=0, sleep=sleeps.append)
    assert mb.search_recordings("t", "a") == [] and len(calls) == 3 and sleeps


def test_infer_ignores_desktop_and_splits_artist_album(tmp_path, make_audio):
    from podbridge.music_library.scanner import read_track
    f = tmp_path / "Desktop" / "Dire Straits - Brothers In Arms" / "01 - One World.mp3"
    make_audio(f, "mp3", {})
    t = read_track(f)
    assert t.artist == "Dire Straits" and t.album == "Brothers In Arms"
    g = tmp_path / "Desktop" / "x.mp3"
    make_audio(g, "mp3", {})
    assert read_track(g).artist in (None, "")


def test_clean_album_and_no_wrong_artist():
    from pathlib import Path
    from podbridge.metadata.enrich import TrackQuery, _pick, clean_album
    from podbridge.metadata.musicbrainz import Candidate
    assert clean_album("Brothers In Arms [Mastering YMS V] (1985) DSF") == "Brothers In Arms"
    assert clean_album("[2020]") is None
    q = TrackQuery(Path("x.dsf"), "f", "One World", "Dire Straits", inferred=frozenset({"artist", "title"}))
    wrong = Candidate("One World", "Maroon Town", "One World", None, 1992, 1, 100, "r", "rel", "musicbrainz")
    right = Candidate("One World", "Dire Straits", "Brothers in Arms", None, 1985, 8, 100, "r2", "rel2", "musicbrainz")
    assert _pick(q, [wrong]) is None
    assert _pick(q, [wrong, right]) is right


def test_pick_prefers_original_year_among_equals():
    from pathlib import Path
    from podbridge.metadata.enrich import TrackQuery, _pick
    from podbridge.metadata.musicbrainz import Candidate
    q = TrackQuery(Path("x"), "f", "Song", "Band")
    new = Candidate("Song", "Band", "Album", None, 2025, 1, 100, "a", "ra", "musicbrainz")
    old = Candidate("Song", "Band", "Album", None, 1985, 1, 100, "b", "rb", "musicbrainz")
    assert _pick(q, [new, old]) is old


def test_library_shows_approved_tags(tmp_path, make_audio):
    from podbridge.app import build_context
    from podbridge.metadata.overrides import save_override
    from podbridge.music_library.scanner import scan_paths
    make_audio(tmp_path / "in" / "Junk Folder" / "01.mp3", "mp3", {})
    ctx = build_context([], console_log=False)
    try:
        ctx.library.import_tracks(scan_paths([tmp_path / "in"]).tracks)
        row = ctx.db.conn.execute("SELECT fingerprint FROM tracks").fetchone()
        save_override(ctx.db, row["fingerprint"], {"title": "Real Title", "artist": "Real Artist", "year": 1985}, None, "musicbrainz")
        shown = ctx.library.all_tracks()[0]
        assert (shown.title, shown.artist, shown.year) == ("Real Title", "Real Artist", 1985)
    finally:
        ctx.close()


def test_fpcalc_install_checks_sum_and_extracts_only_exe(tmp_path):
    import hashlib
    import zipfile
    from podbridge.core.tasks import CancelToken
    from podbridge.metadata import fpcalc_install
    z = tmp_path / "fp.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("x/fpcalc.exe", b"MZ-fake")
        zf.writestr("x/../../evil.txt", b"no")
    good = hashlib.sha256(z.read_bytes()).hexdigest()
    dest = tmp_path / "out"
    fpcalc_install.install_fpcalc(dest, CancelToken(), None, url=z.as_uri(), sha256=good)
    assert [p.name for p in dest.iterdir()] == ["fpcalc.exe"]
    with pytest.raises(fpcalc_install.InstallError):
        fpcalc_install.install_fpcalc(tmp_path / "o2", CancelToken(), None, url=z.as_uri(), sha256="0" * 64)
    assert not (tmp_path / "o2" / "fpcalc.exe").exists()


def test_acoustid_error_message_and_post():
    import io
    import urllib.error
    from podbridge.metadata import acoustid
    from podbridge.metadata.musicbrainz import LookupError_
    seen = {}

    def opener(req):
        seen["data"], seen["method"] = req.data, req.get_method()
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {},
                                     io.BytesIO(b'{"status":"error","error":{"message":"invalid API key"}}'))

    with pytest.raises(LookupError_, match="invalid API key"):
        acoustid.lookup("key", 100, "AQAA", opener=opener)
    assert seen["method"] == "POST" and b"meta=recordings+releases" in seen["data"]


def test_fingerprint_identity_then_ranked_album(tmp_path, monkeypatch):
    from podbridge.core.tasks import CancelToken
    from podbridge.metadata import acoustid, enrich
    from podbridge.metadata.musicbrainz import Candidate

    def cand(album, year, rank, src="musicbrainz", artist="Dire Straits", title="One World"):
        return Candidate(title, artist, album, None, year, 1, 100, "rec", "rel", src, "grp", rank)

    class FakeMB:
        calls = []

        def search_recordings(self, title, artist, album=None, limit=25):
            self.calls.append((title, artist, album))
            return [cand("Collect Your Classic Albums", 2009, 4), cand("Brothers in Arms", 2025, 0)]

        def first_release_year(self, group):
            return 1985

    monkeypatch.setattr(acoustid, "find_fpcalc", lambda: "fpcalc")
    monkeypatch.setattr(acoustid, "fingerprint", lambda p: (100, "fp"))
    monkeypatch.setattr(acoustid, "lookup", lambda key, d, f: [cand("Compilation", 2001, 0, "acoustid")])
    f = tmp_path / "x.dsf"
    f.write_bytes(b"x")
    q = enrich.TrackQuery(f, "fp1", "08 junk", "Wrong Folder Name", "Bad [Album] (1985) DSF", None, None, None,
                          frozenset({"title", "artist", "album"}), True)
    mb = FakeMB()
    sugg, notes = enrich.run_enrichment([q], mb, "key", CancelToken())
    assert sugg and sugg[0].proposed["album"] == "Brothers in Arms" and sugg[0].proposed["year"] == 1985
    assert mb.calls[0][:2] == ("One World", "Dire Straits")  # searched with what the fingerprint identified


def test_flat_album_with_varied_artists_is_one_album():
    from podbridge.device_manager.library import DeviceTrack
    from podbridge.ui.pages.device_library_page import group_tracks
    mk = lambda rel, art, n: DeviceTrack(rel, f"T{n}", art, "Zlote", n, 100.0, "flac", 1)
    tracks = [mk("Rockbox Music/Mata - Zlote/01.flac", "Mata", 1), mk("Rockbox Music/Mata - Zlote/02.flac", "Mata & Beka KSH", 2),
              mk("Rockbox Music/Mata - Zlote/03.flac", "Mata", 3), mk("Rockbox Music/Mata - Zlote/04.flac", "Mata", 4),
              mk("Rockbox Music/Dbl/CD 1/01.flac", "X", 1), mk("Rockbox Music/Dbl/CD 2/01.flac", "X", 1)]
    for t in tracks[4:]:
        pass
    groups = group_tracks(tracks[:4], "albums", "?", "?", "Various")
    assert len(groups) == 1 and groups[0][2] == "Mata"
    two = [DeviceTrack(t.rel, t.title, t.artist, "Dbl", t.track_no, 1.0, "flac", 1) for t in tracks[4:]]
    assert len(group_tracks(two, "albums", "?", "?", "Various")) == 1


def test_artists_view_merges_guest_credits():
    from podbridge.device_manager.library import DeviceTrack
    from podbridge.ui.pages.device_library_page import album_artist, group_tracks
    mk = lambda rel, art, alb, n: DeviceTrack(rel, f"T{n}", art, alb, n, 100.0, "flac", 1)
    mata = [mk("M/Mata/Z/01.flac", "Mata", "Z", 1), mk("M/Mata/Z/02.flac", "Mata & Roxie", "Z", 2),
            mk("M/Mata/Z/03.flac", "Mata, Kizo & Blacha", "Z", 3)]
    assert album_artist(mata) == "Mata"
    sg = [mk("M/SG/B/01.flac", "Simon & Garfunkel", "B", 1), mk("M/SG/B/02.flac", "Simon & Garfunkel", "B", 2)]
    assert album_artist(sg) == "Simon & Garfunkel"
    comp = [mk("M/V/C/01.flac", "A", "C", 1), mk("M/V/C/02.flac", "B", "C", 2), mk("M/V/C/03.flac", "C", "C", 3)]
    assert album_artist(comp) is None
    groups = group_tracks(mata + sg + comp, "artists", "?", "?", "Various")
    names = sorted(g[1] for g in groups)
    assert names == ["A", "B", "C", "Mata", "Simon & Garfunkel"]
    assert next(g for g in groups if g[1] == "Mata")[2] == (1, 3)
