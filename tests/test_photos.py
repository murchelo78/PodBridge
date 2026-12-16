"""Photos for Rockbox iPods."""

import pytest
from PIL import Image

from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.photo_engine import rockbox_photos as rp


def _device(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod")
    return root, identify_device(root, simulated=True)


def _picture(path, size=(2000, 1000), mode="RGB", exif_orientation=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 128))
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        im.save(path, exif=exif.tobytes())
    else:
        im.save(path)
    return path


def test_convert_fits_inside_640x480_and_writes_baseline_jpeg(tmp_path):
    src = _picture(tmp_path / "big.png", (2000, 1000))
    out = tmp_path / "o" / "big.jpg"
    assert rp.convert(src, out) == (640, 320)
    with Image.open(out) as im:
        assert im.format == "JPEG" and not im.info.get("progressive") and im.size == (640, 320)
    assert rp.verify_output(out)


def test_small_pictures_are_not_enlarged_and_alpha_is_flattened(tmp_path):
    src = _picture(tmp_path / "icon.png", (100, 50), mode="RGBA")
    out = tmp_path / "icon.jpg"
    assert rp.convert(src, out) == (100, 50) and rp.verify_output(out)


def test_exif_rotation_is_applied(tmp_path):
    src = _picture(tmp_path / "phone.jpg", (400, 200), exif_orientation=6)  # a sideways picture
    out = tmp_path / "phone_out.jpg"
    assert rp.convert(src, out) == (200, 400)


def test_photos_are_copied_once_listed_and_deleted_only_inside_photos(tmp_path):
    root, device = _device(tmp_path)
    db = Database(tmp_path / "lib.sqlite")
    a = _picture(tmp_path / "in" / "Holiday 1.jpg", (1600, 1200))
    b = _picture(tmp_path / "in" / "Holiday 2.png", (800, 600))
    broken = tmp_path / "in" / "broken.jpg"
    broken.write_bytes(b"not a picture")
    rep = rp.send_photos([a, b, broken], device, db, CancelToken(), work_dir=tmp_path / "w")
    assert (rep.copied, len(rep.failed)) == (2, 1)
    assert sorted(p.rel for p in rp.list_device_photos(device)) == ["Photos/Holiday 1.jpg", "Photos/Holiday 2.jpg"]
    again = rp.send_photos([a, b], device, db, CancelToken(), work_dir=tmp_path / "w2")
    assert (again.copied, again.already_present) == (0, 2)
    # a different picture with the same name is not overwritten
    c = _picture(tmp_path / "other" / "Holiday 1.jpg", (300, 300))
    third = rp.send_photos([c], device, db, CancelToken(), work_dir=tmp_path / "w3")
    assert third.copied == 1 and len(rp.list_device_photos(device)) == 3
    outside = root / "keep.jpg"
    outside.write_bytes(b"x")
    deleted, errors = rp.delete_device_photos(device, ["Photos/Holiday 2.jpg", "keep.jpg", "../x.jpg"], db)
    assert deleted == 1 and len(errors) == 2 and outside.exists()
    assert not (root / "Photos" / "Holiday 2.jpg").exists()
