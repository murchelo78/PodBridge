import shutil
import subprocess
from pathlib import Path

import pytest

from podbridge.audio_engine.cue import decode_cue, parse_cue, split_cue, utf8_cue_bytes
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.eject import eject_device
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.metadata.cleaner import clean_text
from podbridge.settings.store import Settings
from podbridge.music_library.scanner import scan_paths
from podbridge.transfer_queue.rockbox import build_plan, execute_plan

CUE = (
    'PERFORMER "Zespół Łódź"\nTITLE "Płyta żółta"\nFILE "image.wav" WAVE\n'
    '  TRACK 01 AUDIO\n    TITLE "Pierwszy"\n    INDEX 01 00:00:00\n'
    '  TRACK 02 AUDIO\n    TITLE "Drugi"\n    INDEX 01 00:02:00\n'
    '  TRACK 03 AUDIO\n    TITLE "Trzeci"\n    INDEX 01 00:04:00\n'
)


def _image(make_audio, folder: Path) -> Path:
    img = make_audio(folder / "image.wav", "wav", {}, seconds=6)
    return img


def test_cleaner_removes_junk_but_keeps_real_titles():
    assert clean_text("Song [FLAC 24-bit]") == "Song"
    assert clean_text("Song (www.site.com)") == "Song"
    assert clean_text("my_song_title") == "My Song Title"
    assert clean_text("some lower title") == "Some Lower Title"
    for keep in ("ABBA", "Hello (Live)", "Time [Remastered]", "Dub (Version 2)", "iPod Blues"):
        assert clean_text(keep) == keep
    assert clean_text("[FLAC]") == "[FLAC]"  # never empties a value
    assert clean_text(None) is None


@pytest.mark.parametrize("enc", ["cp1250", "cp1251"])
def test_cue_decoding_legacy(tmp_path, enc):
    text = CUE if enc == "cp1250" else CUE.replace("Zespół Łódź", "Группа Звук").replace(
        "Płyta żółta", "Альбом Тишина").replace("Pierwszy", "Первый")
    p = tmp_path / "a.cue"
    p.write_bytes(text.encode(enc))
    sheet = parse_cue(p)
    assert sheet.title in ("Płyta żółta", "Альбом Тишина")
    assert sheet.tracks[2].start == 4.0 and len(sheet.tracks) == 3 and sheet.is_single_image


def test_cue_utf8_bom_and_rewrite(tmp_path):
    p = tmp_path / "a.cue"
    p.write_bytes(b"\xef\xbb\xbf" + CUE.encode("utf-8"))
    assert decode_cue(p.read_bytes())[1] == "utf-8"
    out = utf8_cue_bytes(parse_cue(p), "new.wav")
    assert not out.startswith(b"\xef\xbb\xbf") and b'FILE "new.wav" WAVE' in out
    assert "Płyta żółta".encode() in out


def test_split_cue_with_ffmpeg(tmp_path, make_audio):
    img = _image(make_audio, tmp_path / "alb")
    (tmp_path / "alb" / "a.cue").write_bytes(CUE.encode("cp1250"))
    sheet = parse_cue(tmp_path / "alb" / "a.cue")
    files = split_cue(sheet, img, tmp_path / "out", CancelToken())
    assert [f.name for f in files] == ["01 - Pierwszy.flac", "02 - Drugi.flac", "03 - Trzeci.flac"]
    res = scan_paths([tmp_path / "out"])
    assert len(res.tracks) == 3 and res.albums[0].album == "Płyta żółta"
    assert res.albums[0].album_artist == "Zespół Łódź"


def test_scanner_cue_set_excludes_image(tmp_path, make_audio):
    _image(make_audio, tmp_path / "alb")
    (tmp_path / "alb" / "a.cue").write_bytes(CUE.encode("cp1250"))
    res = scan_paths([tmp_path])
    assert len(res.cue_sets) == 1 and not res.albums


def test_filename_fallback(tmp_path, make_audio):
    make_audio(tmp_path / "Some Band - Great Song.mp3", "mp3", {})
    t = scan_paths([tmp_path]).tracks[0]
    assert t.artist == "Some Band" and t.title == "Great Song"


def test_conversion_path(tmp_path, make_audio, monkeypatch):
    import podbridge.transfer_queue.rockbox as rb
    src = tmp_path / "src"
    make_audio(src / "A" / "B" / "x.mp3", "mp3", {"title": "X", "artist": "A", "album": "B", "track": "1"})
    scan = scan_paths([src])
    monkeypatch.setattr(rb, "ROCKBOX_EXTENSIONS", rb.ROCKBOX_EXTENSIONS - {".mp3"})
    monkeypatch.setattr(rb, "CONVERTIBLE", {".mp3"})
    plan = build_plan(scan.albums, "Music")
    assert plan.needs_ffmpeg and plan.files[0].dest_rel.endswith(".flac")
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                                capacity_bytes=10**9, used_bytes=0), simulated=True)
    rep = execute_plan(plan, dev, Database(tmp_path / "d.sqlite"), CancelToken(), work_dir=tmp_path / "w")
    assert rep.copied == 1 and not rep.failed
    assert (dev.mount_point / plan.files[0].dest_rel).stat().st_size > 0
    assert not list((tmp_path / "w").glob("*")) if (tmp_path / "w").exists() else True


def test_eject_refuses_simulated(tmp_path):
    dev = identify_device(create_simulated_ipod(tmp_path / "i"), simulated=True)
    assert eject_device(dev).reason == "simulated"


def test_cue_resolves_flac_when_sheet_says_wav(tmp_path, make_audio):
    folder = tmp_path / "alb"
    make_audio(folder / "image.flac", "flac", {}, seconds=6)
    (folder / "a.cue").write_bytes(CUE.encode("cp1250"))  # sheet names image.wav
    res = scan_paths([tmp_path])
    assert len(res.cue_sets) == 1 and res.cue_sets[0].image.path.name == "image.flac"


def test_window_level_drop(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    from podbridge.app import build_context
    from podbridge.ui.main import build_window
    QApplication.instance() or QApplication([])
    ctx = build_context([create_simulated_ipod(tmp_path / "sim", model_number="xA450")], console_log=False)
    win, ctrl = build_window(ctx)
    got = []
    monkeypatch.setattr(ctrl, "import_paths", lambda p: got.append(p))
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    ev = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime,
                    Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.dropEvent(ev)
    assert got == [[tmp_path]]
    win.close()
    ctx.close()


def test_ffmpeg_install_verifies_checksum(tmp_path):
    import hashlib, http.server, threading, zipfile
    from podbridge.audio_engine.ffmpeg_install import InstallError, install_ffmpeg
    web = tmp_path / "web"
    web.mkdir()
    with zipfile.ZipFile(web / "pkg.zip", "w") as zf:
        zf.writestr("x/bin/ffmpeg.exe", b"A")
        zf.writestr("x/bin/ffprobe.exe", b"B")
        zf.writestr("x/LICENSE.txt", b"L")
        zf.writestr("../evil.txt", b"E")
    good = hashlib.sha256((web / "pkg.zip").read_bytes()).hexdigest()
    (web / "sums.txt").write_text(f"{good}  pkg.zip\n")
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(web), **k)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/"
    try:
        dest = install_ffmpeg(tmp_path / "ff", CancelToken(), zip_url=base + "pkg.zip", sums_url=base + "sums.txt")
        assert sorted(p.name for p in dest.iterdir()) == ["LICENSE.txt", "ffmpeg.exe", "ffprobe.exe"]
        assert not (tmp_path / "evil.txt").exists()
        (web / "sums.txt").write_text("0" * 64 + "  pkg.zip\n")
        with pytest.raises(InstallError):
            install_ffmpeg(tmp_path / "ff2", CancelToken(), zip_url=base + "pkg.zip", sums_url=base + "sums.txt")
        assert not (tmp_path / "ff2" / "ffmpeg.exe").exists()
    finally:
        srv.shutdown()


def test_replaygain_parse_and_gain():
    from podbridge.replaygain.analyze import Loudness, combine_album, format_gain, format_peak, parse_ebur128
    text = "[Parsed_ebur128_0] t: 1  I: -99 LUFS\n  Summary:\n\n  Integrated loudness:\n    I:         -23.0 LUFS\n  True peak:\n    Peak:       -2.0 dBFS\n"
    loud = parse_ebur128(text)
    assert loud.lufs == -23.0 and loud.gain_db == 5.0 and abs(loud.peak_linear - 0.794328) < 1e-5
    assert format_gain(-6.5) == "-6.50 dB" and format_peak(0.5) == "0.500000"
    album = combine_album([(Loudness(-20, -3), 100.0), (Loudness(-14, -1), 100.0)])
    assert abs(album.lufs - (-16.04)) < 0.05 and album.true_peak_db == -1
    with pytest.raises(Exception):
        parse_ebur128("no summary")


@pytest.mark.parametrize("fmt,ext", [("mp3", ".mp3"), ("flac", ".flac"), ("m4a-alac", ".m4a")])
def test_tags_written_to_copy_only(tmp_path, make_audio, fmt, ext):
    import hashlib
    from podbridge.tagging.writer import has_replaygain, write_tags
    src = make_audio(tmp_path / f"a{ext}", fmt, {"title": "T"})
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    cp = tmp_path / f"copy{ext}"
    cp.write_bytes(src.read_bytes())
    write_tags(cp, {"replaygain_track_gain": "-3.00 dB", "replaygain_track_peak": "0.9", "album": "Alb"})
    assert has_replaygain(cp) and not has_replaygain(src)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before


def test_transfer_with_replaygain_end_to_end(tmp_path, make_audio):
    from podbridge.tagging.writer import has_replaygain
    from podbridge.transfer_queue.prepare import compute_replaygain
    src = tmp_path / "src"
    for n in (1, 2):
        make_audio(src / "A" / "B" / f"{n}.flac", "flac", {"title": f"T{n}", "artist": "A", "album": "B", "track": str(n)}, seconds=2)
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                                capacity_bytes=10**9, used_bytes=0), simulated=True)
    db = Database(tmp_path / "d.sqlite")
    plan = build_plan(scan_paths([src]).albums, "Music")
    prep = compute_replaygain(plan, db, CancelToken())
    assert prep.analyzed == 2 and not prep.failed
    rep = execute_plan(plan, dev, db, CancelToken(), work_dir=tmp_path / "w", patches=prep.patches)
    assert rep.copied == 2 and rep.tagged == 2 and not rep.failed
    copied = sorted((dev.mount_point / "Music/A/B").glob("*.flac"))
    assert all(has_replaygain(c) for c in copied)
    assert not any(has_replaygain(p) for p in src.rglob("*.flac"))  # originals untouched
    # second run: nothing re-copied
    plan2 = build_plan(scan_paths([src]).albums, "Music")
    rep2 = execute_plan(plan2, dev, db, CancelToken(), work_dir=tmp_path / "w", patches=compute_replaygain(plan2, db, CancelToken()).patches)
    assert rep2.copied == 0 and rep2.already_present == 2


def test_m3u8_format_and_relative_paths():
    from podbridge.playlists.m3u import PlaylistEntry, build_m3u8, relative_path
    assert relative_path("Music/A/B/01 - X.mp3", "Playlists/A - B.m3u8") == "../Music/A/B/01 - X.mp3"
    data = build_m3u8([PlaylistEntry("Music/Zespół/Płyta/01 - Żółć.mp3", "Żółć", "Zespół", 61.4)], "Playlists/x.m3u8")
    assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data and b"\\" not in data
    text = data.decode("utf-8")
    assert text.splitlines()[0] == "#EXTM3U" and "#EXTINF:61,Zespół - Żółć" in text
    assert text.splitlines()[-1] == "../Music/Zespół/Płyta/01 - Żółć.mp3"


def test_playlists_written_and_foreign_kept(tmp_path, make_audio):
    src = tmp_path / "src"
    for n in (1, 2):
        make_audio(src / "A" / "B" / f"{n}.mp3", "mp3", {"title": f"T{n}", "artist": "A", "album": "B", "track": str(n)})
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                                capacity_bytes=10**9, used_bytes=0), simulated=True)
    db = Database(tmp_path / "d.sqlite")
    plan = build_plan(scan_paths([src]).albums, "Music")
    rep = execute_plan(plan, dev, db, CancelToken(), playlists=True)
    pl = dev.mount_point / "Playlists" / "A - B.m3u8"
    assert rep.playlists == 1 and pl.read_text("utf-8").count("../Music/A/B/") == 2
    execute_plan(build_plan(scan_paths([src]).albums, "Music"), dev, db, CancelToken(), playlists=True)
    assert len(list((dev.mount_point / "Playlists").iterdir())) == 1  # ours: regenerated in place
    pl.write_text("my own list\n")
    execute_plan(build_plan(scan_paths([src]).albums, "Music"), dev, db, CancelToken(), playlists=True)
    assert pl.read_text() == "my own list\n" and (dev.mount_point / "Playlists" / "A - B (2).m3u8").is_file()


def test_equalizer_math_and_precut():
    from podbridge.rockbox import equalizer as eq
    flat = eq.Preset()
    assert all(abs(v) < 1e-6 for v in eq.response_db(flat, eq.log_grid(50)))
    shelf = eq.Preset(True, 0, (eq.Band(100, 7, 60), *eq.DEFAULT_BANDS[1:]))
    low, high = eq.response_db(shelf, [20, 15000])
    assert 5.5 < low < 6.5 and abs(high) < 0.1  # low shelf: +6 dB at the bottom, nothing at the top
    peak = eq.Preset(True, 0, (eq.DEFAULT_BANDS[0], eq.Band(1000, 10, 80), *eq.DEFAULT_BANDS[2:]))
    assert abs(eq.response_db(peak, [1000])[0] - 8.0) < 0.1
    pre = eq.auto_precut(peak)
    assert 80 <= pre <= 85 and eq.auto_precut(flat) == 0
    cut = eq.Preset(True, 0, (eq.DEFAULT_BANDS[0], eq.Band(1000, 10, -80), *eq.DEFAULT_BANDS[2:]))
    assert eq.auto_precut(cut) == 0  # only cuts: no precut needed


def test_equalizer_cfg_roundtrip_and_real_config():
    from podbridge.rockbox import equalizer as eq
    real = "volume: -31\neq low shelf filter: 32, 7, 11\neq peak filter 1: 64, 10, 10\neq high shelf filter: 16000, 7, 6\n"
    p = eq.parse_cfg(real)
    assert p.bands[0] == eq.Band(32, 7, 11) and p.bands[1] == eq.Band(64, 10, 10) and p.bands[4] == eq.Band(16000, 7, 6)
    p2 = eq.Preset(True, 25, p.bands)
    text = eq.to_cfg(p2)
    assert text.startswith("eq enabled: on\neq precut: 25\neq low shelf filter: 32, 7, 11\n")
    assert eq.parse_cfg(text) == p2
    assert eq.parse_cfg(eq.to_cfg(eq.Preset(True, 0, (eq.Band(5, 1, 999),) + eq.DEFAULT_BANDS[1:]))).bands[0] == eq.Band(20, 5, 240)


def test_equalizer_files_never_overwrite(tmp_path):
    from podbridge.rockbox import eq_files, equalizer as eq
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15"), simulated=True)
    a = eq_files.write_preset(dev, "My: EQ?", eq.BUILTIN["Bass boost"])
    b = eq_files.write_preset(dev, "My: EQ?", eq.BUILTIN["Vocal"])
    assert a != b and a.parent == dev.mount_point / ".rockbox" / "eqs"
    assert eq_files.read_preset(a).bands[0].gain == 60
    assert set(eq_files.list_presets(dev)) == {a.stem, b.stem}
    assert not list(a.parent.glob("*.part"))


def test_equalizer_page_and_curve(tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from podbridge.app import build_context
    from podbridge.ui.main import build_window
    from podbridge.ui.pages.equalizer_page import EqualizerPage
    QApplication.instance() or QApplication([])
    ctx = build_context([create_simulated_ipod(tmp_path / "sim", model_number="xA450")], console_log=False)
    win, ctrl = build_window(ctx)
    page = EqualizerPage(ctrl)
    page.resize(900, 700)
    page.show()
    pos = page.curve.node_pos(1)
    QTest.mousePress(page.curve, Qt.MouseButton.LeftButton, pos=pos.toPoint())
    QTest.mouseMove(page.curve, QPointF(pos.x() + 60, pos.y() - 40).toPoint())
    QTest.mouseRelease(page.curve, Qt.MouseButton.LeftButton)
    b = page.preset().bands[1]
    assert b.gain > 0 and b.cutoff > 64
    assert page.preset().precut > 0  # automatic precut follows the boost
    page.gain[1].setValue(-3.0)
    assert page.preset().bands[1].gain == -30 and page.preset().precut == 0
    page.grab()  # paints without error
    win.close()
    ctx.close()


MB_JSON = {"recordings": [
    {"id": "rec1", "score": 100, "title": "Highway to Hell",
     "artist-credit": [{"name": "AC/DC", "joinphrase": ""}],
     "releases": [
         {"id": "rel-single", "title": "Highway to Hell (single)", "status": "Official", "date": "1979-07-27",
          "release-group": {"primary-type": "Single"}},
         {"id": "rel-album", "title": "Highway to Hell", "status": "Official", "date": "1979-07-27",
          "artist-credit": [{"name": "AC/DC"}], "release-group": {"primary-type": "Album"},
          "media": [{"track": [{"number": "1"}]}]}]},
    {"id": "rec2", "score": 60, "title": "Other Song", "artist-credit": [{"name": "X"}], "releases": []}]}


class _Resp:
    def __init__(self, data: bytes):
        self._d = data
    def read(self):
        return self._d
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def test_musicbrainz_parse_and_client():
    import json
    from podbridge.metadata.musicbrainz import MusicBrainz, parse_recordings
    c = parse_recordings(MB_JSON)
    assert c[0].album == "Highway to Hell" and c[0].release_mbid == "rel-album" and c[0].year == 1979
    assert c[0].track_no == 1 and c[0].album_artist == "AC/DC" and c[1].score == 60
    seen = []
    def opener(req):
        seen.append(req)
        return _Resp(json.dumps(MB_JSON).encode())
    mb = MusicBrainz(opener=opener, min_interval=0, sleep=lambda s: None)
    out = mb.search_recordings('Highway "to" Hell', "AC/DC")
    assert len(out) == 2
    url = seen[0].full_url
    assert url.startswith("https://musicbrainz.org/ws/2/recording?") and "fmt=json" in url
    assert seen[0].get_header("User-agent").startswith("PodBridge/")


def test_musicbrainz_errors_are_reported():
    import urllib.error
    from podbridge.metadata.musicbrainz import LookupError_, MusicBrainz
    def boom(req):
        raise urllib.error.URLError("offline")
    with pytest.raises(LookupError_):
        MusicBrainz(opener=boom, min_interval=0).search_recordings("x", "y")
    def nf(req):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    assert MusicBrainz(opener=nf, min_interval=0).front_cover("abc") is None


def test_enrich_fills_only_missing_and_rejects_weak(tmp_path):
    import json
    from podbridge.metadata.enrich import TrackQuery, run_enrichment
    from podbridge.metadata.musicbrainz import MusicBrainz
    mb = MusicBrainz(opener=lambda r: _Resp(json.dumps(MB_JSON).encode()), min_interval=0, sleep=lambda s: None)
    q = TrackQuery(tmp_path / "a.mp3", "fp1", title="Highway to Hell", artist="AC/DC", album=None, year=None,
                   has_artwork=False)
    wrong = TrackQuery(tmp_path / "b.mp3", "fp2", title="Completely Different", artist="Nobody")
    complete = TrackQuery(tmp_path / "c.mp3", "fp3", title="T", artist="A", album="B", album_artist="A", year=2000)
    out, notes = run_enrichment([q, wrong, complete], mb, None, CancelToken())
    assert len(out) == 1 and not notes
    assert out[0].proposed == {"album": "Highway to Hell", "album_artist": "AC/DC", "year": 1979}  # title/artist kept


def test_enrich_stops_on_network_failure(tmp_path):
    import urllib.error
    from podbridge.metadata.enrich import TrackQuery, run_enrichment
    from podbridge.metadata.musicbrainz import MusicBrainz
    calls = []
    def boom(req):
        calls.append(1)
        raise urllib.error.URLError("offline")
    qs = [TrackQuery(tmp_path / f"{i}.mp3", f"f{i}", title="T", artist="A") for i in range(5)]
    out, notes = run_enrichment(qs, MusicBrainz(opener=boom, min_interval=0), None, CancelToken())
    assert out == [] and len(notes) == 1 and len(calls) == 1


def test_acoustid_parse():
    from podbridge.metadata.acoustid import parse_lookup
    data = {"status": "ok", "results": [{"score": 0.97, "recordings": [
        {"id": "r", "title": "Song", "artists": [{"name": "Band"}], "releases": [{"id": "rel", "title": "Alb", "date": {"year": 2001}}]}]}]}
    c = parse_lookup(data)[0]
    assert (c.title, c.artist, c.album, c.year, c.score, c.source) == ("Song", "Band", "Alb", 2001, 97, "acoustid")
    with pytest.raises(Exception):
        parse_lookup({"status": "error", "error": {"message": "invalid API key"}})


def test_overrides_change_layout_and_copy_tags_only(tmp_path, make_audio):
    from podbridge.metadata.overrides import apply_overrides, save_override
    from podbridge.music_library.repository import quick_fingerprint
    from podbridge.tagging.writer import write_tags  # noqa: F401
    import hashlib
    src = tmp_path / "src"
    f = make_audio(src / "Unknown" / "x.mp3", "mp3", {"title": "Song"})
    before = hashlib.sha256(f.read_bytes()).hexdigest()
    db = Database(tmp_path / "d.sqlite")
    scan = scan_paths([src])
    t = scan.tracks[0]
    save_override(db, quick_fingerprint(t.path, t.size), {"artist": "Band", "album": "Alb", "year": 2001}, None, "musicbrainz")
    albums, patches = apply_overrides(db, scan.albums)
    assert albums[0].album == "Alb" and albums[0].album_artist == "Band"
    assert patches[f] == {"artist": "Band", "album": "Alb", "date": "2001"}
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                                capacity_bytes=10**9, used_bytes=0), simulated=True)
    plan = build_plan(albums, "Music")
    assert plan.files[0].dest_rel == "Music/Band/Alb/Song.mp3"
    rep = execute_plan(plan, dev, db, CancelToken(), work_dir=tmp_path / "w", patches=patches)
    assert rep.copied == 1 and rep.tagged == 1
    from mutagen.id3 import ID3
    tags = ID3(dev.mount_point / "Music/Band/Alb/Song.mp3")
    assert str(tags["TALB"]) == "Alb" and str(tags["TPE1"]) == "Band"
    assert hashlib.sha256(f.read_bytes()).hexdigest() == before  # source untouched


def test_songs_page_enrichment_flow(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from podbridge.app import build_context
    from podbridge.metadata.enrich import Suggestion, TrackQuery
    from podbridge.metadata.musicbrainz import Candidate
    from podbridge.ui.main import build_window
    from podbridge.ui.pages.songs import SongsPage
    from podbridge.ui.widgets.enrich_dialog import EnrichDialog
    QApplication.instance() or QApplication([])
    ctx = build_context([create_simulated_ipod(tmp_path / "sim", model_number="xA450")], console_log=False)
    win, ctrl = build_window(ctx)
    page = SongsPage(ctrl)
    started, applied = [], []
    monkeypatch.setattr(ctrl, "start_enrichment", lambda: started.append(1))
    monkeypatch.setattr(ctrl, "apply_suggestions", lambda s: applied.append(s))
    monkeypatch.setattr(page, "confirm_lookup", lambda: True)
    page.enrich_btn.click()
    assert started == [1] and not page.enrich_btn.isEnabled()
    cand = Candidate("T", "A", "Alb", "A", 2000, 1, 100, "r", "rel", "musicbrainz")
    sugg = [Suggestion(TrackQuery(tmp_path / "a.mp3", "fp"), cand, {"album": "Alb"})]
    dlg = EnrichDialog(sugg)
    dlg.table.item(0, 0).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.CheckState.Unchecked)
    assert dlg.accepted_suggestions()[0].accepted is False
    monkeypatch.setattr(page, "review", lambda s: s)
    page._enrich_ready(sugg, [])
    assert applied and page.enrich_btn.isEnabled()
    win.close()
    ctx.close()


PLUGIN_SRC = '''
from podbridge.plugins_api import AlbumInfo, BaseAlbumProvider
class Mine(BaseAlbumProvider):
    name = "Mine"
    def search_albums(self, query, limit=20):
        return [AlbumInfo("1", "Alb", "Art")]
    def fetch_album(self, album_id, dest_dir, cancel, progress=None):
        return dest_dir
PROVIDERS = [Mine]
'''


def test_plugins_need_trust_and_rehash(tmp_path):
    from podbridge.plugins_api import discover, load_trusted, trust
    settings = Settings(tmp_path / "s.json")
    folder = tmp_path / "plugins"
    folder.mkdir()
    plugin = folder / "mine.py"
    plugin.write_text(PLUGIN_SRC)
    st = discover(settings, folder)
    assert len(st) == 1 and not st[0].trusted
    assert load_trusted(settings, folder) == ([], [])  # untrusted code is never executed
    trust(settings, st[0])
    providers, problems = load_trusted(settings, folder)
    assert not problems and providers[0].search_albums("x")[0].title == "Alb"
    plugin.write_text(PLUGIN_SRC + "\n# edited\n")  # any change revokes trust
    assert not discover(settings, folder)[0].trusted
    assert load_trusted(settings, folder) == ([], [])


def test_broken_plugin_is_contained(tmp_path):
    from podbridge.plugins_api import discover, load_trusted, trust
    settings = Settings(tmp_path / "s.json")
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "bad.py").write_text("raise RuntimeError('boom')")
    trust(settings, discover(settings, folder)[0])
    providers, problems = load_trusted(settings, folder)
    assert providers == [] and "boom" in problems[0]


def test_local_folder_provider(tmp_path, make_audio):
    from podbridge.plugins_api.local_folder import LocalFolderProvider
    make_audio(tmp_path / "AC DC" / "Back in Black" / "1.mp3", "mp3", {})
    (tmp_path / "Empty" / "Nothing").mkdir(parents=True)
    prov = LocalFolderProvider(tmp_path)
    found = prov.search_albums("back black")
    assert [a.title for a in found] == ["Back in Black"] and found[0].track_count == 1
    assert prov.search_albums("nothing") == []
    folder = prov.fetch_album(found[0].id, tmp_path / "dest", CancelToken())
    assert folder == (tmp_path / "AC DC" / "Back in Black").resolve()
    with pytest.raises(ValueError):
        prov.fetch_album("../../etc", tmp_path / "dest", CancelToken())


def test_sources_search_contains_failures_and_fetches(tmp_path, make_audio):
    from podbridge.plugins_api import Hit, discover, search_all, trust, build_providers, fetch
    settings = Settings(tmp_path / "s.json")
    lib = tmp_path / "lib"
    make_audio(lib / "AC DC" / "Back in Black" / "1.mp3", "mp3", {})
    settings.set("source_folder", str(lib))
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "bad.py").write_text(PLUGIN_SRC.replace("return [AlbumInfo", "raise RuntimeError('down')\n        return [AlbumInfo"))
    trust(settings, discover(settings, folder)[0])
    providers, problems = build_providers(settings, folder)
    assert not problems and len(providers) == 2
    hits, notes = search_all(providers, "back black", CancelToken())
    assert [h.album.title for h in hits] == ["Back in Black"] and "down" in notes[0]
    assert fetch(hits[0], CancelToken(), base=tmp_path / "cache").is_dir()
    class NoFolder(type(providers[1])):
        def fetch_album(self, *a, **k):
            return tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        fetch(Hit(NoFolder(), hits[0].album), CancelToken(), base=tmp_path / "cache")


def test_portable_mode_uses_folder_next_to_exe(tmp_path, monkeypatch):
    import sys
    from podbridge.core import paths
    monkeypatch.delenv("PODBRIDGE_HOME", raising=False)
    exe = tmp_path / "PodBridge.exe"
    exe.write_text("x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert paths.portable_home() is None  # no portable.txt: normal per-user folders
    (tmp_path / "portable.txt").write_text("x")
    assert paths.portable_home() == tmp_path.resolve() / "PodBridgeData"
    assert paths.config_dir().parent == tmp_path.resolve() / "PodBridgeData"
