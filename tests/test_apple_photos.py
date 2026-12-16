"""Photos for iPods on the original Apple firmware (photo database + thumbnail files)."""

import struct

import pytest
from PIL import Image

from podbridge.apple_firmware import photodb as pdb
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.photo_engine import apple_photos as ap


def _device(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod")
    return root, identify_device(root, simulated=True)


def _pic(path, size=(1200, 800), color=(200, 30, 30)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def test_thumbnails_have_the_exact_slot_sizes_and_the_right_pixels(tmp_path):
    th = pdb.make_thumbs(_pic(tmp_path / "a.jpg", (400, 100), (255, 0, 0)))
    assert {f: len(v) for f, v in th.items()} == {1036: 4100, 1015: 22880, 1024: 153600, 1019: 691200}
    # 320x240 RGB565: a wide red picture leaves black bars above and below
    mid = struct.unpack_from("<H", th[1024], (120 * 320 + 160) * 2)[0]
    top = struct.unpack_from("<H", th[1024], 0)[0]
    assert mid == 0xF800 and top == 0
    # UYVY: even lines first; the first even line is a black bar (Y near 16..0), the picture line is red-ish
    assert len(th[1019]) == 720 * 480 * 2


def test_new_database_parses_rebuilds_and_grows(tmp_path):
    th = pdb.make_thumbs(_pic(tmp_path / "a.jpg"))
    plan = pdb.add_photos(None, {}, [(10, th), (20, th)])
    db = pdb.check_roundtrip(plan.db)
    assert [p.image_id for p in db.photos] == plan.image_ids == [65, 66]
    assert db.photos[1].slots[1024] == 153600
    again = pdb.add_photos(plan.db, plan.ithmb, [(30, th)])
    assert again.image_ids == [67] and len(again.ithmb[1019]) == 3 * 691200
    pdb.check_files(pdb.parse(again.db), again.ithmb)
    smaller = pdb.remove_photos(again.db, {65})
    assert [p.image_id for p in pdb.parse(smaller).photos] == [66, 67]
    # ids are never reused after a removal
    nxt = pdb.add_photos(smaller, again.ithmb, [(40, th)])
    assert nxt.image_ids == [68]


def test_file_sizes_and_structure_match_the_documented_layout(tmp_path):
    th = pdb.make_thumbs(_pic(tmp_path / "a.jpg"))
    data = pdb.add_photos(None, {}, [(10, th)]).db
    assert data[:4] == b"mhfd" and struct.unpack_from("<I", data, 4)[0] == 0x84
    assert struct.unpack_from("<I", data, 8)[0] == len(data)
    assert struct.unpack_from("<I", data, 16)[0] == 2 and data[48] == 2
    assert data.count(b"mhii") == 1 and data.count(b"mhni") == 4 and data.count(b"mhif") == 4
    assert ":Thumbs:F1024_1.ithmb".encode("utf-16-le") in data


def test_a_database_that_was_not_written_by_podbridge_is_refused(tmp_path):
    th = pdb.make_thumbs(_pic(tmp_path / "a.jpg"))
    plan = pdb.add_photos(None, {}, [(10, th)])
    altered = bytearray(plan.db)
    altered[0x84 + 0x60 - 1] ^= 0  # same bytes: still fine
    pdb.check_roundtrip(bytes(altered))
    altered[60] = 9  # a header byte PodBridge does not write
    with pytest.raises(pdb.PhotoDBError):
        pdb.add_photos(bytes(altered), plan.ithmb, [(1, th)])
    with pytest.raises(pdb.PhotoDBError):
        pdb.add_photos(None, plan.ithmb, [(1, th)])  # thumbnail files without a database are left alone


def test_send_list_and_delete_on_a_device(tmp_path):
    root, device = _device(tmp_path)
    db = Database(tmp_path / "pb.db")
    backups = tmp_path / "backups"
    a = _pic(tmp_path / "src" / "Sunset.jpg", (1000, 700), (10, 120, 200))
    b = _pic(tmp_path / "src" / "Beach.png", (800, 1200), (200, 200, 20))
    assert ap.photos_problem(device) is None
    rep = ap.send_photos([a, b], device, db, CancelToken(), backup_root=backups)
    assert rep.copied == 2 and not rep.failed
    folder = root / "Photos"
    assert (folder / "Photo Database").is_file()
    assert (folder / "Thumbs" / "F1024_1.ithmb").stat().st_size == 2 * 153600
    assert [p.name for p in ap.list_apple_photos(device, db)] == ["Sunset.jpg", "Beach.png"]
    # the same picture again is recognised; nothing is written twice
    again = ap.send_photos([a], device, db, CancelToken(), backup_root=backups)
    assert again.copied == 0 and again.already_present == 1
    assert (folder / "Thumbs" / "F1024_1.ithmb").stat().st_size == 2 * 153600
    # a backup of the first state was taken before the second write (nothing before the very first write)
    ap.send_photos([_pic(tmp_path / "src" / "Third.jpg")], device, db, CancelToken(), backup_root=backups)
    assert any((d / "Photo Database").is_file() for d in backups.glob("photos-*"))
    first = ap.list_apple_photos(device, db)[0]
    deleted, errors = ap.delete_apple_photos(device, [first.image_id], db, backups)
    assert (deleted, errors) == (1, [])
    assert [p.name for p in ap.list_apple_photos(device, db)] == ["Beach.png", "Third.jpg"]
    assert (folder / "Thumbs" / "F1024_1.ithmb").stat().st_size == 3 * 153600  # slots stay, nothing is moved


def test_a_failed_write_puts_everything_back(tmp_path, monkeypatch):
    root, device = _device(tmp_path)
    db = Database(tmp_path / "pb.db")
    ap.send_photos([_pic(tmp_path / "s" / "one.jpg")], device, db, CancelToken(), backup_root=tmp_path / "b")
    folder = root / "Photos"
    before = {p.name: p.read_bytes() for p in [folder / "Photo Database", *(folder / "Thumbs").glob("*")]}
    real = ap._atomic_write
    calls = []

    def flaky(path, data):
        calls.append(path.name)
        if path.name == "Photo Database" and len(calls) < 9:  # the database write of the new batch fails
            raise OSError("disk went away")
        return real(path, data)

    monkeypatch.setattr(ap, "_atomic_write", flaky)
    rep_fail = None
    try:
        ap.send_photos([_pic(tmp_path / "s" / "two.jpg", color=(1, 2, 3))], device, db, CancelToken(),
                       backup_root=tmp_path / "b")
    except OSError as exc:
        rep_fail = exc
    assert rep_fail is not None
    after = {p.name: p.read_bytes() for p in [folder / "Photo Database", *(folder / "Thumbs").glob("*")]}
    assert after == before


def test_other_models_are_refused(tmp_path):
    from dataclasses import replace

    from podbridge.device_profiles.profiles import PROFILES
    root, device = _device(tmp_path)
    classic = replace(device, profile=PROFILES["ipod_classic_6g"])
    assert "iPod Video" in ap.photos_problem(classic)
