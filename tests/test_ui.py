"""Headless GUI smoke tests (Qt 'offscreen' platform)."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from podbridge.app import build_context  # noqa: E402
from podbridge.device_manager.providers import create_simulated_ipod  # noqa: E402
from podbridge.ui.main import build_window  # noqa: E402


@pytest.fixture
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(app, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)

    return False


def _db_tracks(db_file) -> int:
    """Track count of an iTunesDB that a worker may be swapping right now (Windows then denies access)."""
    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    try:
        return len(parse_itunesdb(db_file.read_bytes()).tracks)
    except PermissionError:
        return -1


@pytest.fixture
def window(qapp, tmp_path):
    sim = create_simulated_ipod(tmp_path / "sim", model_number="xA450", rockbox_version="3.15")
    ctx = build_context([sim], console_log=False)
    win, controller = build_window(ctx)
    win.show()
    controller.start()
    yield qapp, ctx, win, controller
    controller.stop()
    win.close()
    ctx.close()


def test_device_detected_and_shown(window):
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    d = controller.active_device()
    assert d.simulated
    assert win.overview.device_title.text() == d.name
    assert not win.overview.sim_badge.isHidden()
    assert "3.15" in win.overview.chip_rockbox.text()


def test_drop_import_flow(window, tmp_path, make_audio):
    app, ctx, win, controller = window
    for i in (1, 2):
        make_audio(tmp_path / "in" / "A" / "B" / f"{i}.mp3", "mp3",
                   {"title": f"S{i}", "artist": "A", "album": "B", "track": str(i)})
    messages = []
    controller.message.connect(messages.append)
    assert pump(app, lambda: controller.active_device() is not None)
    sim_root = controller.active_device().mount_point
    asked = []

    def fake_choose(device):  # replaces the modal folder picker
        asked.append(device)
        (sim_root / "Music").mkdir(exist_ok=True)
        return sim_root / "Music"

    win.choose_music_root = fake_choose
    win.overview.drop.paths_dropped.emit([tmp_path / "in"])
    assert pump(app, lambda: bool(messages))
    assert "tracks: 2" in messages[0]
    assert len(asked) == 1  # first transfer to this iPod asks for the music folder once
    assert pump(app, lambda: len(messages) >= 2)
    assert "Verified copy" in messages[-1] and "copied: 2" in messages[-1]
    assert (sim_root / "Music" / "A" / "B" / "01 - S1.mp3").is_file()
    assert ctx.library.count() == 2
    assert pump(app, lambda: win.overview.recent.count() == 2)
    songs = win.stack.widget(1)
    assert songs.proxy.rowCount() == 2
    songs.search.setText("S1")
    assert songs.proxy.rowCount() == 1


def test_all_nav_pages_exist(window):
    app, ctx, win, controller = window
    pump(app, lambda: controller.active_device() is not None)
    for row in range(win.sidebar.count()):
        win.sidebar.setCurrentRow(row)
        app.processEvents()
    assert win.stack.count() == 18
    win.grab()


def test_theme_switch(window):
    app, ctx, win, controller = window
    ctx.settings.set("theme", "dark")
    win.apply_theme()
    from podbridge.ui import theme
    assert theme.DARK.panel in app.styleSheet()
    ctx.settings.set("theme", "light")
    win.apply_theme()
    assert theme.LIGHT.panel in app.styleSheet() and theme.DARK.bg not in app.styleSheet()


def test_accent_presets_change_tokens():
    from podbridge.ui import theme
    for key in theme.ACCENTS:
        for pref in ("dark", "light"):
            t = theme.tokens_for(pref, key)
            assert t.accent.startswith("#") and len(t.accent) == 7 and t.accent_text in ("#000000", "#ffffff")
    assert theme.tokens_for("dark", "green") == theme.DARK
    assert theme.tokens_for("dark", "blue").accent != theme.DARK.accent
    assert theme.tokens_for("dark", "nonsense") == theme.DARK


def test_backup_diagnostics_rockbox_pages(window, tmp_path):
    app, ctx, win, controller = window
    from podbridge.ui.pages.backup_page import BackupPage
    from podbridge.ui.pages.diagnostics_page import DiagnosticsPage
    from podbridge.ui.pages.rockbox_page import RockboxManagerPage
    pages = {type(win.stack.widget(i)): win.stack.widget(i) for i in range(win.stack.count())}
    assert pump(app, lambda: controller.active_device() is not None)
    backup, diag, rb = pages[BackupPage], pages[DiagnosticsPage], pages[RockboxManagerPage]
    rb.reload()
    assert rb.overview is not None and rb.overview.installed
    backup.reload()
    backup.create_btn.click()
    assert backup._busy
    assert pump(app, lambda: not backup._busy)
    assert backup.snapshots and backup.files.rowCount() > 0
    from PySide6.QtCore import Qt
    backup.files.item(0, 0).setCheckState(Qt.CheckState.Checked)
    backup.confirm = lambda _t: True
    backup.restore_btn.click()
    assert pump(app, lambda: not backup._busy)
    diag.run()
    assert pump(app, lambda: bool(diag.findings), timeout=20)
    out = tmp_path / "report.txt"
    diag.choose_path = lambda: out
    diag._export()
    assert out.read_text(encoding="utf-8").startswith("PodBridge diagnostics")


def test_wrapped_page_builds_from_plays(window, tmp_path):
    app, ctx, win, controller = window
    from datetime import datetime
    from podbridge.statistics.playback import Play
    from podbridge.ui.pages.wrapped_page import WrappedPage
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), WrappedPage))
    assert pump(app, lambda: controller.active_device() is not None)
    uid = controller.active_device().uid
    controller._plays[uid] = [Play(datetime(2026, 3, d), 200_000, 200_000, "Rockbox Music/A/B/01 - x.mp3") for d in (1, 2, 3)]
    page.refresh()
    assert page.data is not None and page.stack.count() >= 5
    page._go(1)
    out = tmp_path / "w.png"
    page.choose_path = lambda: out
    page._save()
    assert out.is_file() and out.stat().st_size > 1000


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="FFmpeg required")
def test_split_by_cue_from_device_library(window):
    import subprocess
    app, ctx, win, controller = window
    from podbridge.ui.pages.device_library_page import DeviceLibraryPage
    assert pump(app, lambda: controller.active_device() is not None)
    dev = controller.active_device()
    folder = dev.mount_point / "Rockbox Music" / "Img Band - Img Album"
    folder.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=6", "-c:a", "flac",
                    str(folder / "image.flac")], check=True)
    (folder / "image.cue").write_text('PERFORMER "Img Band"\nTITLE "Img Album"\nFILE "image.flac" WAVE\n'
        '  TRACK 01 AUDIO\n    TITLE "A"\n    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n    TITLE "B"\n    INDEX 01 00:03:00\n', encoding="utf-8")
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), DeviceLibraryPage))
    page.choose_cue_albums = lambda images: (images, True)
    page._split_cue()
    assert pump(app, lambda: (folder / "02 - B.flac").is_file() and not (folder / "image.flac").exists()
                and not (folder / "image.cue").exists(), timeout=30)
    assert not (folder / "image.cue").exists()


def test_sources_page_sends_album_to_ipod(window, tmp_path, make_audio):
    app, ctx, win, controller = window
    from podbridge.ui.pages.sources_page import SourcesPage
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), SourcesPage))
    assert pump(app, lambda: controller.active_device() is not None)
    lib = tmp_path / "nas"
    for n in (1, 2):
        make_audio(lib / "Dire Straits" / "Brothers in Arms" / f"{n:02d} - Song {n}.flac", "flac",
                   {"title": f"Song {n}", "artist": "Dire Straits", "album": "Brothers in Arms", "tracknumber": str(n)})
    page.choose_folder = lambda: lib
    page._choose_folder()
    assert page.providers and ctx.settings.get("source_folder") == str(lib)
    page.query.setText("brothers")
    page.search()
    assert pump(app, lambda: bool(page.hits))
    assert page.table.rowCount() == 1 and page.table.item(0, 0).text() == "Brothers in Arms"
    page.table.selectRow(0)
    assert page.send_btn.isEnabled()
    device = controller.active_device()

    def fake_choose(_device):  # replaces the modal folder picker
        (device.mount_point / "Music").mkdir(exist_ok=True)
        return device.mount_point / "Music"

    win.choose_music_root = fake_choose
    page.send()
    msgs = []
    controller.message.connect(msgs.append)
    ok = pump(app, lambda: any(device.mount_point.rglob("*Song 2.flac")), timeout=30)
    assert ok, (msgs, [str(p) for p in device.mount_point.rglob("*") if p.is_file()][:20])
    assert (lib / "Dire Straits" / "Brothers in Arms" / "01 - Song 1.flac").is_file()  # source untouched


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="FFmpeg required")
def test_drop_asks_where_music_goes_and_remembers_apple(window, tmp_path, make_audio):
    app, ctx, win, controller = window
    from pathlib import Path
    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.device_manager.destinations import Destination
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    before = len(parse_itunesdb(db_file.read_bytes()).tracks)
    (device.mount_point / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "in" / "Band" / "Record"
    for n in (1, 2):
        make_audio(src / f"{n:02d} - S{n}.flac", "flac", {"title": f"S{n}", "artist": "Band", "album": "Record", "track": str(n)}, 1.0)
    asked = []

    def fake_choose(_device, options):
        asked.append(options)
        return Destination.APPLE, True

    win.choose_destination = fake_choose
    controller.import_paths([tmp_path / "in"])
    assert pump(app, lambda: _db_tracks(db_file) == before + 2, timeout=60)
    assert asked and Destination.BOTH in asked[0]
    assert ctx.device_config.destination(device.uid) is Destination.APPLE  # remembered
    assert not list(device.mount_point.rglob("*S1.flac"))  # nothing went to the Rockbox folders
    asked.clear()  # second drop of the same album: no question now, and no duplicates
    controller.import_paths([tmp_path / "in"])
    pump(app, lambda: False, timeout=4)
    assert not asked and _db_tracks(db_file) == before + 2


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="FFmpeg required")
def test_cue_image_is_always_split_for_the_apple_firmware(window, tmp_path):
    import subprocess
    from pathlib import Path
    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.device_manager.destinations import Destination
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    (device.mount_point / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    before = len(parse_itunesdb(db_file.read_bytes()).tracks)
    folder = tmp_path / "in" / "Img Band - Img Album"
    folder.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=6", "-c:a", "flac",
                    str(folder / "image.flac")], check=True)
    (folder / "image.cue").write_text('PERFORMER "Img Band"\nTITLE "Img Album"\nFILE "image.flac" WAVE\n'
        '  TRACK 01 AUDIO\n    TITLE "A"\n    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n    TITLE "B"\n    INDEX 01 00:03:00\n', encoding="utf-8")
    ctx.device_config.set_destination(device.uid, Destination.APPLE)
    asked = []
    win.choose_cue_mode = lambda count: asked.append(count) or ("copy", False)  # would produce one huge track
    controller.import_paths([tmp_path / "in"])
    assert pump(app, lambda: _db_tracks(db_file) == before + 2, timeout=60)
    titles = sorted(t.title for t in parse_itunesdb(db_file.read_bytes()).tracks[before:])
    assert titles == ["A", "B"] and not asked


def test_delete_selected_tracks_from_the_apple_database_view(window):
    from pathlib import Path

    from PySide6.QtCore import Qt

    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.ui.pages.device_library_page import DeviceLibraryPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    music = device.mount_point / "iPod_Control" / "Music" / "F00"
    music.mkdir(parents=True, exist_ok=True)
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    sample = (Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes()
    db_file.write_bytes(sample)
    before = parse_itunesdb(sample)
    victim = before.tracks[3]
    victim_file = victim.file_path(device.mount_point)
    victim_file.parent.mkdir(parents=True, exist_ok=True)
    victim_file.write_bytes(b"audio")
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), DeviceLibraryPage))
    controller.read_apple_db()
    assert pump(app, lambda: not isinstance(controller.apple_db(device.uid), type(None)))
    page._set_view("apple")
    assert page.delete_btn.isEnabled()
    page.table.selectRow(next(r for r in range(page.proxy.rowCount())
                              if page.proxy.index(r, 0).data(Qt.ItemDataRole.DisplayRole) == victim.display_title))
    asked = []
    page.confirm = lambda text: asked.append(text) or True
    page._delete_selected()
    assert pump(app, lambda: _db_tracks(db_file) == len(before.tracks) - 1, timeout=20)
    assert asked and not victim_file.exists()
    assert victim.id not in {t.id for t in parse_itunesdb(db_file.read_bytes()).tracks}


def test_apple_playlists_create_add_rename_delete_from_the_apple_view(window):
    from pathlib import Path


    from podbridge.ui.pages.device_library_page import DeviceLibraryPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), DeviceLibraryPage))
    controller.read_apple_db()
    assert pump(app, lambda: controller.apple_db(device.uid) is not None)
    page._set_view("apple")
    assert page.manage_btn.isEnabled() and page.add_btn.isEnabled()

    def names():
        return [p.name for p in controller.apple_playlists(device)]

    page.table.selectRow(0)
    page.choose_playlist = lambda existing: "Road trip"
    page._add_to_playlist()
    assert pump(app, lambda: "Road trip" in names(), timeout=20)
    mine = next(p for p in controller.apple_playlists(device) if p.name == "Road trip")
    assert len(mine.track_ids) == 1

    page.table.selectRow(1)
    page.choose_playlist = lambda existing: next(k for k in existing if k.startswith("Road trip"))
    page._add_to_playlist()
    assert pump(app, lambda: len(next(p for p in controller.apple_playlists(device)
                                      if p.name == "Road trip").track_ids) == 2, timeout=20)

    page.pick_apple_playlist = lambda labels: next(k for k in labels if k.startswith("Road trip"))
    page.pick_apple_action = lambda: "rename"
    page.ask_playlist_name = lambda current: "Holiday"
    page._manage_apple_playlists()
    assert pump(app, lambda: "Holiday" in names() and "Road trip" not in names(), timeout=20)

    page.pick_apple_playlist = lambda labels: next(k for k in labels if k.startswith("Holiday"))
    page.pick_apple_action = lambda: "delete"
    page.confirm = lambda text: True
    page._manage_apple_playlists()
    assert pump(app, lambda: "Holiday" not in names(), timeout=20)


def test_videos_are_sent_to_the_apple_database_when_chosen(window, tmp_path):
    import subprocess
    from pathlib import Path

    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.audio_engine import ffmpeg
    if ffmpeg.find_tool("ffmpeg") is None:
        pytest.skip("FFmpeg required")
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    (device.mount_point / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    before = len(parse_itunesdb(db_file.read_bytes()).tracks)
    src = tmp_path / "clip.mp4"
    subprocess.run([ffmpeg.find_tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24",
                    "-f", "lavfi", "-i", "sine=frequency=330", "-t", "1", "-c:v", "libx264", "-c:a", "aac", str(src)],
                   check=True)
    options = {o.value for o in controller.video_options(device)}
    assert "apple" in options
    ctx.settings.set("video_destination", "apple")
    controller.send_videos([src])
    assert pump(app, lambda: _db_tracks(db_file) == before + 1, timeout=60)


def test_apple_videos_are_listed_and_can_be_deleted_on_the_videos_page(window):
    from pathlib import Path

    from podbridge.apple_firmware import dbadd
    from podbridge.apple_firmware.dbtree import parse_tree, serialize_tree
    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.ui.pages.videos_page import VideosPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    root = parse_tree((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    movie = device.mount_point / "iPod_Control" / "Music" / "F07" / "MOVI.m4v"
    movie.parent.mkdir(parents=True, exist_ok=True)
    movie.write_bytes(b"video")
    dbadd.add_track(root, dbadd.NewTrack(title="My movie", artist="", album="Videos", location=":iPod_Control:Music:F07:MOVI.m4v",
                                         size=5, length_ms=1000, filetype_desc="M4V video file", kind="video"))
    db_file.write_bytes(serialize_tree(root))
    before = len(parse_itunesdb(db_file.read_bytes()).tracks)
    assert [t.title for t in parse_itunesdb(db_file.read_bytes()).tracks if t.is_video] == ["My movie"]
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), VideosPage))
    controller.read_apple_db()
    assert pump(app, lambda: controller.apple_db(device.uid) is not None)
    page.reload()
    assert page.tabs.buttons["apple"].isEnabled()
    page.tabs.select("apple")
    row = next(r for r, x in enumerate(page._rows) if x[0] == "apple")
    assert page.table.item(row, 0).text() == "My movie"
    page.table.selectRow(row)
    asked = []
    page.confirm = lambda text: asked.append(text) or True
    page._delete()
    assert pump(app, lambda: _db_tracks(db_file) == before - 1, timeout=20)
    assert asked
    assert pump(app, lambda: not movie.exists(), timeout=20)


def test_album_from_a_source_asks_for_the_destination_even_when_one_is_remembered(window, tmp_path, make_audio):
    from pathlib import Path

    from podbridge.apple_firmware.itunesdb import parse_itunesdb
    from podbridge.device_manager.destinations import Destination
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    (device.mount_point / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    ctx.device_config.set_destination(device.uid, Destination.APPLE)
    before = len(parse_itunesdb(db_file.read_bytes()).tracks)
    src = tmp_path / "in" / "Band" / "Record"
    make_audio(src / "01 - S1.flac", "flac", {"title": "S1", "artist": "Band", "album": "Record", "track": "1"}, 1.0)
    asked = []

    def fake_choose(_device, options):
        asked.append(options)
        return None, False  # cancel: nothing is copied

    win.choose_destination = fake_choose
    controller.import_paths([tmp_path / "in"])  # a normal import: the remembered answer is used silently
    assert pump(app, lambda: _db_tracks(db_file) == before + 1, timeout=60)
    assert not asked
    controller.import_paths([tmp_path / "in"], ask_destination=True)  # what a source download does
    assert pump(app, lambda: bool(asked), timeout=30)
    assert Destination.APPLE in asked[0]


def test_photos_page_sends_and_deletes(window, tmp_path):
    from PIL import Image

    from podbridge.ui.pages.photos_page import PhotosPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    pic = tmp_path / "Sunset.jpg"
    Image.new("RGB", (1000, 700), (10, 120, 200)).save(pic)
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), PhotosPage))
    page.pick_files = lambda: [pic]
    page._add()
    target = device.mount_point / "Photos" / "Sunset.jpg"
    assert pump(app, lambda: target.is_file(), timeout=20)
    assert pump(app, lambda: bool(controller.device_photos(device.uid)), timeout=20)
    page.reload()
    assert page.table.rowCount() == 1
    page.table.selectRow(0)
    page.confirm = lambda text: True
    page._delete()
    assert pump(app, lambda: not target.exists(), timeout=20)


def test_playlists_page_lists_and_edits_apple_playlists_on_its_own_tab(window):
    from pathlib import Path

    from podbridge.ui.pages.device_library_page import DeviceLibraryPage
    from podbridge.ui.pages.playlists_page import PlaylistsPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    db_file = device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"
    db_file.write_bytes((Path(__file__).parent / "data" / "itunesdb_5g_sample.bin").read_bytes())
    controller.read_apple_db()
    assert pump(app, lambda: controller.apple_db(device.uid) is not None)
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), PlaylistsPage))
    page.reload()
    page.tabs.select("apple")
    page.ask_name = lambda: "Mix"
    page.pick_tracks = lambda tracks: [tracks[0].rel]
    page._new()
    assert pump(app, lambda: any(page.list.item(i).text() == "Mix" for i in range(page.list.count())), timeout=20)
    page.list.setCurrentRow(next(i for i in range(page.list.count()) if page.list.item(i).text().startswith("Mix")))
    assert page._apple is not None and page.add_btn.isEnabled()
    page.pick_tracks = lambda tracks: [tracks[0].rel, tracks[1].rel]
    page._add_tracks()
    assert pump(app, lambda: page._apple is not None and len(page._apple.track_ids) == 3, timeout=20)
    assert page.table.rowCount() == 3
    first = page._apple.track_ids[0]
    page.table.selectRow(0)
    page._move(1)
    assert pump(app, lambda: page._apple is not None and page._apple.track_ids[1] == first, timeout=20)
    page.confirm_delete = lambda name: True
    page._delete()
    assert pump(app, lambda: not any(page.list.item(i).text().startswith("Mix") for i in range(page.list.count())), timeout=20)
    lib = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), DeviceLibraryPage))
    lib._set_view("apple")
    assert lib.tags_btn.isHidden() and lib.dupes_btn.isHidden() and lib.cue_btn.isHidden()
    lib._set_view("files")
    assert not lib.tags_btn.isHidden()


def test_photos_page_apple_tab_sends_lists_and_deletes(window, tmp_path):
    from PIL import Image

    from podbridge.ui.pages.photos_page import PhotosPage
    app, ctx, win, controller = window
    assert pump(app, lambda: controller.active_device() is not None)
    device = controller.active_device()
    pic = tmp_path / "Dusk.jpg"
    Image.new("RGB", (900, 600), (90, 20, 140)).save(pic)
    page = next(win.stack.widget(i) for i in range(win.stack.count()) if isinstance(win.stack.widget(i), PhotosPage))
    page.reload()
    assert page.tabs.buttons["apple"].isEnabled()
    page.tabs.select("apple")
    page.pick_files = lambda: [pic]
    page._add()
    db_file = device.mount_point / "Photos" / "Photo Database"
    assert pump(app, lambda: db_file.is_file(), timeout=30)
    assert pump(app, lambda: (page.reload() or page.table.rowCount()) == 1, timeout=30)
    assert page.table.item(0, 0).text() == "Dusk.jpg"
    page.table.selectRow(0)
    page.confirm = lambda text: True
    page._delete()
    assert pump(app, lambda: (page.reload() or page.table.rowCount()) == 0, timeout=30)
    page.tabs.select("rockbox")
    assert page.table.rowCount() == 0 or all(page._rows[r][0] == "rockbox" for r in range(page.table.rowCount()))
