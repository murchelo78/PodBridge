import io
from pathlib import Path

import pytest
from PIL import Image

from podbridge.artwork.covers import is_baseline_jpeg, prepare_cover_jpeg
from podbridge.backup.device_backup import backup_device_metadata
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.config import DeviceConfigStore, relative_to_mount
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.music_library.scanner import scan_paths
from podbridge.settings.store import Settings
from podbridge.transfer_queue.paths import sanitize_component, track_filename
from podbridge.transfer_queue.rockbox import NotEnoughSpace, build_plan, execute_plan


def test_sanitize():
    assert "/" not in sanitize_component("a/b") and ":" not in sanitize_component("a:b")
    assert sanitize_component("  name. ") == "name"
    assert sanitize_component("CON") == "_CON"
    assert sanitize_component("") == "Unknown"
    assert len(sanitize_component("x" * 500)) <= 120
    assert track_filename(3, 1, 1, "Song", ".MP3") == "03 - Song.mp3"
    assert track_filename(3, 2, 2, "Song", ".flac") == "2-03 - Song.flac"
    assert track_filename(None, None, 1, "Song", ".mp3") == "Song.mp3"


def test_cover_is_baseline_square_300():
    img = Image.new("RGB", (800, 500), (200, 10, 10))
    buf = io.BytesIO()
    img.save(buf, "JPEG", progressive=True)
    assert not is_baseline_jpeg(buf.getvalue())
    out = prepare_cover_jpeg(buf.getvalue())
    assert is_baseline_jpeg(out)
    assert Image.open(io.BytesIO(out)).size == (300, 300)
    rgba = Image.new("RGBA", (50, 80), (0, 0, 0, 0))
    b2 = io.BytesIO(); rgba.save(b2, "PNG")
    assert Image.open(io.BytesIO(prepare_cover_jpeg(b2.getvalue()))).mode == "RGB"


def test_backup_snapshots_and_dedupe(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    (root / ".rockbox" / "eqs").mkdir()
    (root / ".rockbox" / "eqs" / "a.cfg").write_text("eq")
    dev = identify_device(root, simulated=True)
    backups = tmp_path / "b"
    snap = backup_device_metadata(dev, backups)
    assert snap and (snap / "iPod_Control/iTunes/iTunesDB").is_file()
    assert (snap / ".rockbox/eqs/a.cfg").is_file() and (snap / ".rockbox/config.cfg").is_file()
    assert backup_device_metadata(dev, backups) is None  # unchanged -> no duplicate snapshot
    for i in range(12):
        (root / ".rockbox" / "config.cfg").write_text(f"v{i}")
        backup_device_metadata(dev, backups)
    assert len([p for p in (backups / dev.uid.replace(":", "_")).iterdir() if p.is_dir()]) == 10


def test_device_config_and_override(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod", model_number="xZ999")
    dev = identify_device(root, simulated=True)
    store = DeviceConfigStore(Settings(tmp_path / "s.json"))
    assert store.apply_overrides(dev).profile is None
    store.update(dev.uid, model_override="A003")
    d2 = store.apply_overrides(dev)
    assert d2.profile.key == "ipod_video_5g" and d2.model_source == "user" and d2.nominal_capacity_gb == 60
    # a model read from the device always wins over a stale override
    good = identify_device(create_simulated_ipod(tmp_path / "i2", model_number="xB029"), simulated=True)
    store.update(good.uid, model_override="A003")
    assert store.apply_overrides(good).profile.key == "ipod_classic_6g"
    (root / "Music" / "x").mkdir(parents=True)
    assert store.set_music_root(dev, root / "Music") == "Music"
    assert store.music_root(dev.uid) == "Music"
    with pytest.raises(ValueError):
        store.set_music_root(dev, tmp_path)
    assert relative_to_mount(root, root) == ""


@pytest.fixture
def rig(tmp_path, make_audio):
    src = tmp_path / "src"
    for n in (1, 2):
        make_audio(src / "Art" / "Alb" / f"{n}.mp3", "mp3",
                   {"title": f"T{n}", "artist": "Art", "album": "Alb", "track": str(n)})
    make_audio(src / "Art" / "Alb" / "9.m4a", "m4a-alac", {"title": "T9", "artist": "Art", "album": "Alb", "track": "9"})
    Image.new("RGB", (600, 600), (1, 2, 3)).save(src / "Art" / "Alb" / "cover.jpg", "JPEG", progressive=True)
    ipod = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                 capacity_bytes=10**9, used_bytes=0)
    return src, identify_device(ipod, simulated=True), Database(tmp_path / "db.sqlite")


def test_transfer_end_to_end(rig):
    src, dev, db = rig
    scan = scan_paths([src])
    plan = build_plan(scan.albums, "Music")
    assert sorted(f.dest_rel for f in plan.files) == [
        "Music/Art/Alb/01 - T1.mp3", "Music/Art/Alb/02 - T2.mp3", "Music/Art/Alb/09 - T9.m4a"]
    rep = execute_plan(plan, dev, db, CancelToken())
    assert rep.copied == 3 and not rep.failed
    out = dev.mount_point / "Music/Art/Alb"
    assert (out / "01 - T1.mp3").read_bytes() == (src / "Art/Alb/1.mp3").read_bytes()  # bit-for-bit
    cover = (out / "cover.jpg").read_bytes()
    assert is_baseline_jpeg(cover) and Image.open(io.BytesIO(cover)).size == (300, 300)
    assert not list(dev.mount_point.rglob("*.part"))
    assert db.conn.execute("SELECT COUNT(*) FROM transfers").fetchone()[0] == 3
    # second run: nothing is copied again
    rep2 = execute_plan(build_plan(scan_paths([src]).albums, "Music"), dev, db, CancelToken())
    assert rep2.copied == 0 and rep2.already_present == 3


def test_never_overwrites_different_file(rig):
    src, dev, db = rig
    target = dev.mount_point / "Music/Art/Alb/01 - T1.mp3"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"user's own different file")
    rep = execute_plan(build_plan(scan_paths([src]).albums, "Music"), dev, db, CancelToken())
    assert target.read_bytes() == b"user's own different file"
    assert (target.parent / "01 - T1 (2).mp3").is_file() and rep.copied == 3


def test_not_enough_space_copies_nothing(rig):
    src, dev, db = rig
    import podbridge.transfer_queue.rockbox as rb
    plan = build_plan(scan_paths([src]).albums, "Music")
    old = rb.FREE_SPACE_BUFFER
    rb.FREE_SPACE_BUFFER = 10**15
    try:
        with pytest.raises(NotEnoughSpace):
            execute_plan(plan, dev, db, CancelToken())
    finally:
        rb.FREE_SPACE_BUFFER = old
    assert not (dev.mount_point / "Music").exists()


def test_cancel_leaves_no_partial_files(rig):
    src, dev, db = rig
    token = CancelToken()
    token.cancel()
    rep = execute_plan(build_plan(scan_paths([src]).albums, "Music"), dev, db, token)
    assert rep.cancelled and rep.copied == 0
    assert not list(dev.mount_point.rglob("*.part")) and not list(dev.mount_point.rglob("cover.jpg"))


def test_unsupported_extension_skipped(tmp_path, make_audio):
    f = make_audio(tmp_path / "a.mp3", "mp3", {"title": "x", "album": "y", "artist": "z"})
    scan = scan_paths([f])
    scan.albums[0].tracks[0].path = tmp_path / "a.m4b"
    plan = build_plan(scan.albums, "Music")
    assert not plan.files and len(plan.unsupported) == 1


def test_destination_implemented_filter(tmp_path):
    from podbridge.device_manager.destinations import IMPLEMENTED, Destination, resolve_destination
    both = identify_device(create_simulated_ipod(tmp_path / "a", rockbox_version="3.15"), simulated=True)
    assert resolve_destination(both, None, IMPLEMENTED).needs_dialog  # Rockbox + Apple: ask
    assert resolve_destination(both, Destination.APPLE, IMPLEMENTED).destination is Destination.APPLE
    only_rockbox = frozenset({Destination.ROCKBOX})  # e.g. the Apple database cannot be written
    assert resolve_destination(both, None, only_rockbox).destination is Destination.ROCKBOX
    apple = identify_device(create_simulated_ipod(tmp_path / "b"), simulated=True)
    assert resolve_destination(apple, None, IMPLEMENTED).destination is Destination.APPLE
    assert resolve_destination(apple, None, only_rockbox).impossible


def test_progress_reports_inside_a_single_large_file(tmp_path, make_audio, monkeypatch):
    import podbridge.transfer_queue.rockbox as rb
    monkeypatch.setattr(rb, "PROGRESS_INTERVAL", 0.0)
    f = make_audio(tmp_path / "big.wav", "wav", {"title": "big", "artist": "a", "album": "b"}, seconds=60)
    assert f.stat().st_size > 3_000_000
    dev = identify_device(create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15",
                                                capacity_bytes=10**9, used_bytes=0), simulated=True)
    seen = []
    rep = execute_plan(build_plan(scan_paths([f]).albums, "Music"), dev,
                       Database(tmp_path / "d.db"), CancelToken(),
                       lambda frac, text: seen.append((frac, text)))
    assert rep.copied == 1
    fracs = [x for x, _ in seen]
    assert len(fracs) > 6 and fracs == sorted(fracs) and 0 < fracs[len(fracs) // 2] < 1
    assert "MB/s" in seen[-2][1] and "%" in seen[-2][1]


def test_retagged_transfer_does_not_duplicate_and_cleanup(rig):
    from podbridge.device_manager.cleanup import delete_files, find_duplicates
    from podbridge.device_manager.library import scan_device_library
    src, dev, db = rig
    scan = scan_paths([src])
    execute_plan(build_plan(scan.albums, "Music"), dev, db, CancelToken())
    # same source, different album name (e.g. approved MusicBrainz tags) -> new folder
    albums = scan_paths([src]).albums
    for a in albums:
        a.album = (a.album or "X") + " Fixed"
    rep = execute_plan(build_plan(albums, "Music"), dev, db, CancelToken())
    assert rep.copied == 0 and rep.already_present > 0
    # force a real duplicate on the device and clean it up
    tracks = scan_device_library(dev)
    one = dev.mount_point / tracks[0].rel
    dup = one.parent.parent / "Other" / one.name
    dup.parent.mkdir(parents=True)
    dup.write_bytes(one.read_bytes())
    import os
    os.utime(one, (1, 1))
    groups = find_duplicates(scan_device_library(dev), dev.mount_point)
    assert len(groups) == 1 and groups[0].keep.rel.endswith("Other/" + one.name)
    n, errs = delete_files(dev, [t.rel for t in groups[0].extras], db)
    assert n == 1 and not errs and not one.exists() and dup.exists()
    n, errs = delete_files(dev, ["../evil.mp3", ".rockbox/rockbox.ipod"], db)
    assert n == 0 and len(errs) == 2
