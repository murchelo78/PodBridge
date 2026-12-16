"""ArtworkDB writing (in memory). Fixture: the ArtworkDB of one iPod Video 5G (ids only, no personal data)."""
import io
import struct
from pathlib import Path

import pytest
from PIL import Image

from podbridge.apple_firmware import artwork as A
from podbridge.apple_firmware import dbadd, dbtree

DATA = Path(__file__).parent / "data"


def _db():
    return (DATA / "artworkdb_5g_sample.bin").read_bytes()


def _ithmb():
    return {1028: bytes(160000), 1029: bytes(640000)}


def _jpeg(color, size=(500, 500)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", quality=95)
    return buf.getvalue()


def test_artworkdb_round_trips_exactly():
    root = dbtree.parse_artwork_tree(_db())
    assert dbtree.serialize_tree(root) == _db()
    assert dbtree.validate_tree(root) == []


def test_add_covers_appends_and_keeps_old_data():
    ith = {1028: bytes([7]) * 160000, 1029: bytes([9]) * 640000}
    res = A.add_covers(_db(), ith, [(b"\x01" * 8, _jpeg((255, 0, 0))), (b"\x02" * 8, _jpeg((0, 0, 255)))])
    assert res.image_ids == [108, 109]
    assert len(res.ithmb[1028]) == 160000 + 2 * 20000 and len(res.ithmb[1029]) == 640000 + 2 * 80000
    assert res.ithmb[1028][:160000] == ith[1028] and res.ithmb[1029][:640000] == ith[1029]
    first = A.decode_thumbnail(res.ithmb[1029], 1029, 640000).getpixel((100, 100))
    second = A.decode_thumbnail(res.ithmb[1028], 1028, 160000 + 20000).getpixel((50, 50))
    assert first[0] > 240 and first[1] < 10 and first[2] < 10
    assert second[2] > 240 and second[0] < 10
    root = dbtree.parse_artwork_tree(res.db)
    assert dbtree.validate_tree(root) == []
    assert A.image_ids_in_use(res.db)[b"\x02" * 8] == 109
    old = dbtree.parse_artwork_tree(_db())
    assert [bytes(i.header) for i in A._images(root)[:8]] == [bytes(i.header) for i in A._images(old)]
    # the next id moves on, so a second run continues the sequence
    again = A.add_covers(res.db, res.ithmb, [(b"\x03" * 8, _jpeg((0, 255, 0)))])
    assert again.image_ids == [110]


def test_non_square_cover_gets_black_bars():
    res = A.add_covers(_db(), _ithmb(), [(b"\x01" * 8, _jpeg((255, 255, 255), (400, 200)))])
    img = A.decode_thumbnail(res.ithmb[1029], 1029, 640000)
    assert img.getpixel((100, 100))[0] > 240 and img.getpixel((100, 5)) == (0, 0, 0)


def test_refuses_damaged_or_unexpected_files():
    with pytest.raises(A.ArtworkError):
        A.add_covers(b"junk", _ithmb(), [(b"\x01" * 8, _jpeg((1, 2, 3)))])
    with pytest.raises(A.ArtworkError):
        A.add_covers(_db(), {1028: bytes(100), 1029: bytes(640000)}, [(b"\x01" * 8, _jpeg((1, 2, 3)))])
    with pytest.raises(A.ArtworkError):
        A.add_covers(_db(), {1028: bytes(160000)}, [(b"\x01" * 8, _jpeg((1, 2, 3)))])
    with pytest.raises(A.ArtworkError):
        A.add_covers(_db(), _ithmb(), [(b"\x01" * 7, _jpeg((1, 2, 3)))])
    with pytest.raises(Exception):  # an unreadable picture must fail before anything is changed
        A.add_covers(_db(), _ithmb(), [(b"\x01" * 8, b"not a picture")])


def test_link_tracks_sets_and_clears_ids():
    root = dbtree.parse_tree((DATA / "itunesdb_5g_sample.bin").read_bytes())
    tracks = root.find(b"mhit")
    first = bytes(tracks[0].header[dbadd.O_DBID:dbadd.O_DBID + 8])
    struct.pack_into("<I", tracks[1].header, dbadd.O_ART_ID, 108)  # stale link to an image that does not exist
    valid = {struct.unpack_from("<I", t.header, dbadd.O_ART_ID)[0] for t in tracks} - {108}
    cleared = A.link_tracks(root, {first: 200}, existing_image_ids=valid)
    assert cleared == 1
    assert struct.unpack_from("<I", tracks[0].header, dbadd.O_ART_ID)[0] == 200
    assert struct.unpack_from("<I", tracks[1].header, dbadd.O_ART_ID)[0] == 0
