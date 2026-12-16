"""Removing tracks from the Apple database: tree, play counts, artwork and the files on the iPod."""
import dataclasses
import struct
from pathlib import Path

import pytest

from podbridge.apple_firmware import artwork as art
from podbridge.apple_firmware import dbadd, dbremove, playcounts
from podbridge.apple_firmware.dbtree import parse_tree, serialize_tree, validate_tree
from podbridge.apple_firmware.itunesdb import parse_itunesdb
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.music_library.scanner import scan_paths
from podbridge.transfer_queue import apple
from podbridge.transfer_queue.apple import execute_apple, plan_apple, remove_from_ipod

DATA = Path(__file__).parent / "data"
SAMPLE = DATA / "itunesdb_5g_sample.bin"


def _tables_ok(root):
    for section in root.children:
        if not section.children or section.children[0].tag != b"mhlp":
            continue
        for p in section.children[0].children:
            if p.header[0x14] != 1:
                continue
            n = sum(1 for c in p.children if c.tag == b"mhip")
            assert struct.unpack_from("<I", p.header, 0x10)[0] == n
            for m in p.children:
                if m.tag != b"mhod":
                    continue
                if dbadd._mhod_kind(m) == 52:
                    c = struct.unpack_from("<I", m.body, 4)[0]
                    assert sorted(struct.unpack_from(f"<{c}I", m.body, 48)) == list(range(n))
                if dbadd._mhod_kind(m) == 53:
                    k = struct.unpack_from("<I", m.body, 4)[0]
                    entries = [struct.unpack_from("<III", m.body, 16 + 12 * i) for i in range(k)]
                    assert all(e[2] > 0 and e[1] + e[2] <= n for e in entries)


def _nt(i, album="Alb", artist="Art"):
    return dbadd.NewTrack(title=f"T{i}", artist=artist, album=album, location=f":iPod_Control:Music:F00:AA{i:02d}.m4a",
                          size=1000 + i, length_ms=2000, track_no=i)


def test_removing_original_tracks_cleans_every_place():
    root = parse_tree(SAMPLE.read_bytes())
    before = parse_itunesdb(SAMPLE.read_bytes())
    pick = {before.tracks[2].id, before.tracks[5].id}
    res = dbremove.remove_tracks(root, pick)
    assert len(res.locations) == 2 and res.positions == [2, 5] and len(res.dbids) == 2
    assert validate_tree(root) == []
    data = serialize_tree(root)
    after = parse_itunesdb(data)
    assert [t.id for t in after.tracks] == [t.id for t in before.tracks if t.id not in pick]
    old = {t.id: dataclasses.asdict(t) for t in before.tracks}
    assert all(dataclasses.asdict(t) == old[t.id] for t in after.tracks)
    _tables_ok(parse_tree(data))
    kept_items = [struct.unpack_from("<I", i.header, 0x18)[0] for i in parse_tree(data).find(b"mhip")]
    assert kept_items and not (set(kept_items) & pick)  # no playlist keeps a removed track
    assert any(struct.unpack_from("<I", i.header, 0x18)[0] in pick for i in parse_tree(SAMPLE.read_bytes()).find(b"mhip"))


def test_add_then_remove_returns_to_the_original_tracks_and_drops_empty_albums():
    root = parse_tree(SAMPLE.read_bytes())
    before = parse_itunesdb(SAMPLE.read_bytes())
    ids = [dbadd.add_track(root, _nt(i)) for i in range(3)]
    albums_with = len(dbadd._find_list(root, 4).children)
    res = dbremove.remove_tracks(root, set(ids))
    assert res.albums_removed == 1 and len(dbadd._find_list(root, 4).children) == albums_with - 1
    data = serialize_tree(root)
    after = parse_itunesdb(data)
    assert [dataclasses.asdict(t) for t in after.tracks] == [dataclasses.asdict(t) for t in before.tracks]
    _tables_ok(parse_tree(data))
    # a track whose album still has other tracks leaves the album alone
    root = parse_tree(SAMPLE.read_bytes())
    a, b = dbadd.add_track(root, _nt(1)), dbadd.add_track(root, _nt(2))
    assert dbremove.remove_tracks(root, {a}).albums_removed == 0
    assert dbremove.remove_tracks(root, {b}).albums_removed == 1


def test_unknown_or_empty_selection_is_refused():
    root = parse_tree(SAMPLE.read_bytes())
    with pytest.raises(dbremove.DBRemoveError):
        dbremove.remove_tracks(root, {999999})
    with pytest.raises(dbremove.DBRemoveError):
        dbremove.remove_tracks(root, set())


def test_play_counts_entries_follow_their_tracks():
    head = bytearray(b"mhdp" + struct.pack("<III", 96, 28, 4) + bytes(80))
    entries = [struct.pack("<7I", i + 1, 0, 0, 0, 256, 0, 0) for i in range(4)]
    data = bytes(head) + b"".join(entries)
    out = playcounts.drop_entries(data, [1, 3, 99])
    assert struct.unpack_from("<III", out, 4) == (96, 28, 2) and len(out) == 96 + 2 * 28
    assert [struct.unpack_from("<I", out, 96 + 28 * i)[0] for i in range(2)] == [1, 3]
    with pytest.raises(playcounts.PlayCountsError):
        playcounts.drop_entries(data[:-1], [0])
    with pytest.raises(playcounts.PlayCountsError):
        playcounts.drop_entries(b"nope" + bytes(40), [0])


def test_remove_images_keeps_the_rest():
    db = (DATA / "artworkdb_5g_sample.bin").read_bytes()
    out = art.remove_images(db, {101, 105})
    assert sorted(art.image_ids_in_use(out).values()) == [100, 102, 103, 104, 106, 107]
    assert art.remove_images(db, set()) == db


# ---- on a (simulated) iPod -------------------------------------------------------------------------------------

def _ipod_with_album(tmp_path, make_audio):
    from PIL import Image
    root = create_simulated_ipod(tmp_path / "ipod")
    (root / "iPod_Control" / "iTunes" / "iTunesDB").write_bytes(SAMPLE.read_bytes())
    (root / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    folder = root / "iPod_Control" / "Artwork"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ArtworkDB").write_bytes((DATA / "artworkdb_5g_sample.bin").read_bytes())
    (folder / "F1028_1.ithmb").write_bytes(bytes(160000))
    (folder / "F1029_1.ithmb").write_bytes(bytes(640000))
    device = identify_device(root, simulated=True)
    src = tmp_path / "src" / "Rem Artist" / "Rem Album"
    for n, name in enumerate(("One", "Two", "Three"), 1):
        make_audio(src / f"0{n} {name}.flac", "flac",
                   {"title": name, "artist": "Rem Artist", "album": "Rem Album", "track": f"{n}/3"}, 1.0)
    Image.new("RGB", (300, 300), (0, 200, 0)).save(src / "cover.jpg", "JPEG")
    db = Database(tmp_path / "lib.sqlite")
    rep = execute_apple(plan_apple(scan_paths([src.parent.parent]).albums), device, db, CancelToken(),
                        tmp_path / "backups", work_dir=tmp_path / "work")
    assert rep.added == 3 and rep.covers == 3
    n_tracks = len(parse_itunesdb((root / "iPod_Control/iTunes/iTunesDB").read_bytes()).tracks)
    head = b"mhdp" + struct.pack("<III", 96, 28, n_tracks) + bytes(80)
    (root / "iPod_Control/iTunes/Play Counts").write_bytes(
        head + b"".join(struct.pack("<7I", i + 1, 0, 0, 0, 256, 0, 0) for i in range(n_tracks)))
    return root, device, db


def test_remove_deletes_database_entries_files_covers_and_play_counts(tmp_path, make_audio):
    root, device, db = _ipod_with_album(tmp_path, make_audio)
    ipod_db = root / "iPod_Control/iTunes/iTunesDB"
    before = parse_itunesdb(ipod_db.read_bytes())
    new = [t for t in before.tracks if t.album == "Rem Album"]
    files = [t.file_path(root) for t in new]
    assert all(f is not None and f.is_file() for f in files)
    ids = [t.id for t in new[:2]]
    rep = remove_from_ipod(device, ids, db, tmp_path / "backups")
    assert (rep.removed, rep.files_deleted, rep.db_error, rep.files_failed) == (2, 2, None, [])
    assert rep.covers_removed == 2 and rep.backup
    after = parse_itunesdb(ipod_db.read_bytes())
    assert [t.id for t in after.tracks] == [t.id for t in before.tracks if t.id not in ids]
    assert not files[0].exists() and not files[1].exists() and files[2].is_file()
    assert len(art.image_ids_in_use((root / "iPod_Control/Artwork/ArtworkDB").read_bytes())) == 8 + 1
    counts = (root / "iPod_Control/iTunes/Play Counts").read_bytes()
    assert struct.unpack_from("<I", counts, 12)[0] == len(after.tracks)
    _tables_ok(parse_tree(ipod_db.read_bytes()))
    # the safety copy still holds the database as it was
    assert (rep.backup / "iPod_Control/iTunes/iTunesDB").read_bytes() != ipod_db.read_bytes()
    # removing the last one empties the album
    rep2 = remove_from_ipod(device, [new[2].id], db, tmp_path / "backups")
    assert rep2.removed == 1 and not files[2].exists()
    assert len(parse_itunesdb(ipod_db.read_bytes()).tracks) == len(before.tracks) - 3


def test_failed_swap_restores_everything_and_keeps_the_files(tmp_path, make_audio, monkeypatch):
    root, device, db = _ipod_with_album(tmp_path, make_audio)
    ipod_db = root / "iPod_Control/iTunes/iTunesDB"
    snapshot = {p: p.read_bytes() for p in (root / "iPod_Control").rglob("*") if p.is_file() and "Music" not in p.parts}
    tracks = [t for t in parse_itunesdb(ipod_db.read_bytes()).tracks if t.album == "Rem Album"]
    files = [t.file_path(root) for t in tracks]
    real = apple._swap

    def flaky(live, data, original):
        if live.name == "iTunesDB":
            raise OSError("disk full")
        return real(live, data, original)

    monkeypatch.setattr(apple, "_swap", flaky)
    rep = remove_from_ipod(device, [t.id for t in tracks], db, tmp_path / "backups")
    assert rep.removed == 0 and rep.db_error == "disk full" and rep.files_deleted == 0
    assert all(f.is_file() for f in files)
    for p, content in snapshot.items():
        assert p.read_bytes() == content, p


def test_a_file_outside_the_music_folder_is_never_deleted(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod")
    victim = root / "precious.txt"
    victim.write_text("keep")
    assert apple._music_file(root, ":..:precious.txt") is None
    assert apple._music_file(root, ":precious.txt") is None
    assert victim.read_text() == "keep"
