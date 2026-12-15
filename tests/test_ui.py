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
    assert win.stack.count() == 17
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
