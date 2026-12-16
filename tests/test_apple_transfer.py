"""Sending music to an iPod with the original Apple firmware (verified copy + iTunesDB update)."""

import dataclasses
from pathlib import Path

import pytest

from podbridge.apple_firmware.itunesdb import parse_itunesdb
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.music_library.scanner import scan_paths
from podbridge.transfer_queue.apple import execute_apple, plan_apple

SAMPLE = Path(__file__).parent / "data" / "itunesdb_5g_sample.bin"


def _ipod(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod")
    (root / "iPod_Control" / "iTunes" / "iTunesDB").write_bytes(SAMPLE.read_bytes())
    (root / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    return root, identify_device(root, simulated=True)


def _db(tmp_path):
    return Database(tmp_path / "lib.sqlite")


def test_plan_converts_lossless_and_copies_m4a_and_mp3(tmp_path, make_audio):
    src = tmp_path / "src" / "Artist" / "Album"
    make_audio(src / "01 One.flac", "flac", {"title": "One", "artist": "Artist", "album": "Album", "track": "1"})
    make_audio(src / "02 Two.m4a", "m4a-alac", {"title": "Two", "artist": "Artist", "album": "Album", "track": "2"})
    make_audio(src / "03 Three.mp3", "mp3", {"title": "Three", "artist": "Artist", "album": "Album", "track": "3"})
    items = plan_apple(scan_paths([src.parent.parent]).albums)
    actions = {i.track.path.stem[3:]: i.action for i in items}
    assert actions == {"One": "alac", "Two": "copy", "Three": "copy"}  # MP3 is copied as is


def test_album_is_copied_verified_and_added_to_the_database(tmp_path, make_audio):
    root, device = _ipod(tmp_path)
    src = tmp_path / "src" / "New Artist" / "New Album"
    for n, name in enumerate(("One", "Two"), 1):
        make_audio(src / f"0{n} {name}.flac", "flac",
                   {"title": name, "artist": "New Artist", "album": "New Album", "track": f"{n}/2", "date": "2001"}, 1.0)
    make_audio(src / "03 Three.mp3", "mp3",
               {"title": "Three", "artist": "New Artist", "album": "New Album", "track": "3/3", "date": "2001"}, 1.0)
    before = parse_itunesdb((root / "iPod_Control/iTunes/iTunesDB").read_bytes())
    db = _db(tmp_path)
    rep = execute_apple(plan_apple(scan_paths([src.parent.parent]).albums), device, db, CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert (rep.added, rep.converted, len(rep.skipped), rep.failed, rep.db_error) == (3, 2, 0, [], None)  # 2 FLAC converted to ALAC + 1 MP3 copied
    assert rep.backup and (rep.backup / "iPod_Control/iTunes/iTunesDB").read_bytes() == SAMPLE.read_bytes()
    after = parse_itunesdb((root / "iPod_Control/iTunes/iTunesDB").read_bytes())
    assert len(after.tracks) == len(before.tracks) + 3
    old = {t.id: dataclasses.asdict(t) for t in before.tracks}
    new = [t for t in after.tracks if t.id not in old]
    assert all(dataclasses.asdict(t) == old[t.id] for t in after.tracks if t.id in old)
    assert sorted(t.title for t in new) == ["One", "Three", "Two"] and {t.album for t in new} == {"New Album"}
    assert sorted(t.track_no for t in new) == [1, 2, 3] and {t.year for t in new} == {2001}
    for t in new:
        f = t.file_path(root)
        assert f is not None and f.is_file() and f.stat().st_size == t.size and t.length_ms == pytest.approx(1000, abs=60)
    # a second run of the same album changes nothing
    again = execute_apple(plan_apple(scan_paths([src.parent.parent]).albums), device, db, CancelToken(),
                          tmp_path / "backups", work_dir=tmp_path / "work2")
    assert again.added == 0 and again.already_present == 3
    assert len(parse_itunesdb((root / "iPod_Control/iTunes/iTunesDB").read_bytes()).tracks) == len(after.tracks)


def test_signed_database_is_refused_before_anything_is_copied(tmp_path, make_audio):
    root, device = _ipod(tmp_path)
    data = bytearray(SAMPLE.read_bytes())
    data[0x58:0x58 + 20] = b"\x11" * 20  # pretend the database is hash-signed
    (root / "iPod_Control/iTunes/iTunesDB").write_bytes(bytes(data))
    src = tmp_path / "src" / "A" / "B"
    make_audio(src / "01 X.flac", "flac", {"title": "X", "artist": "A", "album": "B"})
    rep = execute_apple(plan_apple(scan_paths([src.parent.parent]).albums), device, _db(tmp_path), CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert rep.added == 0 and rep.db_error
    assert (root / "iPod_Control/iTunes/iTunesDB").read_bytes() == bytes(data)
    assert not list((root / "iPod_Control/Music").rglob("*.m4a"))


def test_cancel_removes_the_files_of_this_run_and_keeps_the_database(tmp_path, make_audio):
    root, device = _ipod(tmp_path)
    src = tmp_path / "src" / "A" / "B"
    for n in (1, 2, 3):
        make_audio(src / f"0{n} T{n}.flac", "flac", {"title": f"T{n}", "artist": "A", "album": "B"})
    token = CancelToken()
    calls = {"n": 0}

    def progress(_f, _t):
        calls["n"] += 1
        if calls["n"] == 3:
            token.cancel()

    rep = execute_apple(plan_apple(scan_paths([src.parent.parent]).albums), device, _db(tmp_path), token,
                        tmp_path / "backups", progress=progress, work_dir=tmp_path / "work")
    assert rep.cancelled and rep.added == 0
    assert (root / "iPod_Control/iTunes/iTunesDB").read_bytes() == SAMPLE.read_bytes()
    assert not list((root / "iPod_Control/Music").rglob("*.m4a"))


# ---- cover art -------------------------------------------------------------------------------------------------

ART_SAMPLE = Path(__file__).parent / "data" / "artworkdb_5g_sample.bin"


def _ipod_with_art(tmp_path):
    root, device = _ipod(tmp_path)
    art = root / "iPod_Control" / "Artwork"
    art.mkdir(parents=True, exist_ok=True)
    (art / "ArtworkDB").write_bytes(ART_SAMPLE.read_bytes())
    (art / "F1028_1.ithmb").write_bytes(bytes(160000))
    (art / "F1029_1.ithmb").write_bytes(bytes(640000))
    return root, device


def _album_with_cover(tmp_path, make_audio, with_cover=True):
    from PIL import Image
    src = tmp_path / "src" / "Cov Artist" / "Cov Album"
    for n, name in enumerate(("One", "Two"), 1):
        make_audio(src / f"0{n} {name}.flac", "flac",
                   {"title": name, "artist": "Cov Artist", "album": "Cov Album", "track": f"{n}/2"}, 1.0)
    if with_cover:
        Image.new("RGB", (400, 400), (255, 0, 0)).save(src / "cover.jpg", "JPEG")
    return src.parent.parent


def test_covers_are_added_to_the_artwork_database_and_linked(tmp_path, make_audio):
    import struct

    from podbridge.apple_firmware import artwork as art
    from podbridge.apple_firmware.dbtree import parse_tree
    root, device = _ipod_with_art(tmp_path)
    top = _album_with_cover(tmp_path, make_audio)
    rep = execute_apple(plan_apple(scan_paths([top]).albums), device, _db(tmp_path), CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert (rep.added, rep.covers, rep.cover_note, rep.db_error) == (2, 2, None, None)
    folder = root / "iPod_Control" / "Artwork"
    db = (folder / "ArtworkDB").read_bytes()
    assert len(art.image_ids_in_use(db)) == 10
    assert len((folder / "F1028_1.ithmb").read_bytes()) == 160000 + 2 * 20000
    assert len((folder / "F1029_1.ithmb").read_bytes()) == 640000 + 2 * 80000
    tree = parse_tree((root / "iPod_Control/iTunes/iTunesDB").read_bytes())
    in_use = art.image_ids_in_use(db)
    linked = 0
    for t in tree.find(b"mhit"):
        dbid = bytes(t.header[0x70:0x78])
        if dbid in in_use:
            assert struct.unpack_from("<I", t.header, 0x160)[0] == in_use[dbid]
            linked += 1
    assert linked == 10  # the 8 images that were already there plus the 2 new ones
    assert sorted(i for i in in_use.values() if i >= 108) == [108, 109]
    assert rep.backup and (rep.backup / "iPod_Control/Artwork/ArtworkDB").read_bytes() == ART_SAMPLE.read_bytes()


def test_no_cover_file_means_no_artwork_change(tmp_path, make_audio):
    root, device = _ipod_with_art(tmp_path)
    top = _album_with_cover(tmp_path, make_audio, with_cover=False)
    rep = execute_apple(plan_apple(scan_paths([top]).albums), device, _db(tmp_path), CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert (rep.added, rep.covers, rep.cover_note) == (2, 0, None)
    assert (root / "iPod_Control/Artwork/ArtworkDB").read_bytes() == ART_SAMPLE.read_bytes()


def test_ipod_without_artwork_database_still_gets_the_music(tmp_path, make_audio):
    root, device = _ipod(tmp_path)  # no Artwork folder at all
    top = _album_with_cover(tmp_path, make_audio)
    rep = execute_apple(plan_apple(scan_paths([top]).albums), device, _db(tmp_path), CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert rep.added == 2 and rep.covers == 0 and rep.cover_note and rep.db_error is None


def test_failure_while_writing_artwork_restores_everything(tmp_path, make_audio, monkeypatch):
    from podbridge.transfer_queue import apple
    root, device = _ipod_with_art(tmp_path)
    top = _album_with_cover(tmp_path, make_audio)
    real = apple._swap

    def flaky(live, data, original):
        if live.name == "ArtworkDB":
            raise OSError("disk full")
        return real(live, data, original)

    monkeypatch.setattr(apple, "_swap", flaky)
    rep = execute_apple(plan_apple(scan_paths([top]).albums), device, _db(tmp_path), CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert rep.added == 0 and rep.db_error == "disk full"
    folder = root / "iPod_Control" / "Artwork"
    assert (folder / "ArtworkDB").read_bytes() == ART_SAMPLE.read_bytes()
    assert len((folder / "F1028_1.ithmb").read_bytes()) == 160000 and len((folder / "F1029_1.ithmb").read_bytes()) == 640000
    assert (root / "iPod_Control/iTunes/iTunesDB").read_bytes() == SAMPLE.read_bytes()
    assert not any((root / "iPod_Control/Music").rglob("*.m4a"))
