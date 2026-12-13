import os
import struct
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from podbridge.apple_firmware.itunesdb import ITunesDBError, parse_itunesdb


def mhod(kind: int, text: str) -> bytes:
    raw = text.encode("utf-16-le")
    body = struct.pack("<IIII", 1, len(raw), 0, 0) + raw
    return b"mhod" + struct.pack("<III", 24, 24 + len(body), kind) + b"\0" * 8 + body


def mhit(tid: int, title: str, artist: str, album: str, loc: str, plays: int = 3) -> bytes:
    hdr = bytearray(244)
    hdr[0:4] = b"mhit"
    mh = [mhod(1, title), mhod(4, artist), mhod(3, album), mhod(2, loc)]
    body = b"".join(mh)
    struct.pack_into("<III", hdr, 4, 244, 244 + len(body), len(mh))
    struct.pack_into("<I", hdr, 16, tid)
    hdr[24:28] = b" 3PM"
    struct.pack_into("<I", hdr, 36, 1234)
    struct.pack_into("<I", hdr, 40, 200000)
    struct.pack_into("<I", hdr, 44, 5)
    struct.pack_into("<I", hdr, 52, 1985)
    struct.pack_into("<I", hdr, 56, 192)
    struct.pack_into("<H", hdr, 62, 44100)
    struct.pack_into("<I", hdr, 80, plays)
    return bytes(hdr) + body


def build_db(tracks: list[bytes], playlist_ids: list[int]) -> bytes:
    mhlt = b"mhlt" + struct.pack("<III", 92, len(tracks), 0) + b"\0" * 76 + b"".join(tracks)
    sd1 = b"mhsd" + struct.pack("<III", 96, 96 + len(mhlt), 1) + b"\0" * 80 + mhlt
    items = b"".join(b"mhip" + struct.pack("<III", 76, 76, 0) + b"\0" * 8 + struct.pack("<I", i) + b"\0" * 48
                     for i in playlist_ids)
    title = mhod(1, "Road")
    yp = bytearray(108)
    yp[0:4] = b"mhyp"
    struct.pack_into("<IIII", yp, 4, 108, 108 + len(title) + len(items), 1, len(playlist_ids))
    yp[20] = 0
    mhyp = bytes(yp) + title + items
    mhlp = b"mhlp" + struct.pack("<III", 92, 1, 0) + b"\0" * 76 + mhyp
    sd2 = b"mhsd" + struct.pack("<III", 96, 96 + len(mhlp), 2) + b"\0" * 80 + mhlp
    body = sd1 + sd2
    head = bytearray(244)
    head[0:4] = b"mhbd"
    struct.pack_into("<IIII", head, 4, 244, 244 + len(body), 1, 0x73)
    struct.pack_into("<I", head, 20, 2)
    return bytes(head) + body


def test_parse_synthetic_db():
    data = build_db([mhit(10, "Money", "Dire Straits", "Brothers", ":iPod_Control:Music:F00:AAAA.mp3"),
                     mhit(11, "Why Worry", "Dire Straits", "Brothers", ":iPod_Control:Music:F01:BBBB.mp3")], [11, 10])
    db = parse_itunesdb(data)
    assert db.version == 0x73 and [t.title for t in db.tracks] == ["Money", "Why Worry"]
    t = db.tracks[0]
    assert (t.artist, t.album, t.year, t.track_no, t.play_count, t.filetype, t.sample_rate) == (
        "Dire Straits", "Brothers", 1985, 5, 3, "MP3 ", 44100)
    assert db.playlists[0].title == "Road" and db.playlists[0].track_ids == [11, 10]
    from pathlib import Path
    assert t.file_path(Path("/x")) == Path("/x/iPod_Control/Music/F00/AAAA.mp3")


def test_damaged_db_raises_not_crashes():
    data = build_db([mhit(10, "A", "B", "C", ":a:b.mp3")], [10])
    for bad in (b"", b"nope" * 20, data[:300], data[:len(data) // 2], data[:4] + b"\xff" * 40):
        with pytest.raises(ITunesDBError):
            parse_itunesdb(bad)
    # random corruption must never raise anything but ITunesDBError
    import random
    rnd = random.Random(1)
    for _ in range(200):
        buf = bytearray(data)
        for _ in range(5):
            buf[rnd.randrange(len(buf))] = rnd.randrange(256)
        try:
            parse_itunesdb(bytes(buf))
        except ITunesDBError:
            pass


def test_apple_view_in_page(tmp_path):
    from PySide6.QtWidgets import QApplication
    from podbridge.app import build_context
    from podbridge.device_manager.providers import create_simulated_ipod
    from podbridge.ui.main import build_window
    from podbridge.ui.pages.device_library_page import DeviceLibraryPage
    app = QApplication.instance() or QApplication([])
    root = create_simulated_ipod(tmp_path / "ipod", model_number="xA450")
    (root / "iPod_Control" / "iTunes").mkdir(parents=True, exist_ok=True)
    (root / "iPod_Control" / "iTunes" / "iTunesDB").write_bytes(
        build_db([mhit(10, "Money", "Dire Straits", "Brothers", ":iPod_Control:Music:F00:AAAA.mp3")], [10]))
    ctx = build_context([root], console_log=False)
    win, controller = build_window(ctx)
    win.show()
    controller.start()
    try:
        def pump(cond, t=10):
            end = time.time() + t
            while time.time() < end:
                app.processEvents()
                if cond():
                    return True
                time.sleep(0.01)
            return False
        assert pump(lambda: controller.active_device() is not None)
        page = DeviceLibraryPage(controller)
        page._set_view("apple")
        uid = controller.active_device().uid
        assert pump(lambda: controller.apple_db(uid) is not None)
        assert not isinstance(controller.apple_db(uid), str), controller.apple_db(uid)
        app.processEvents()
        assert page.apple_model.rowCount() == 1, (page._view, page.status.text(), controller.apple_db(uid))
        assert "1" in page.status.text()
        assert page.apple_model.data(page.apple_model.index(0, 0)) == "Money"
        page._set_view("files")
        assert page.proxy.sourceModel() is page.model
    finally:
        controller.stop()
        win.close()
        ctx.close()
