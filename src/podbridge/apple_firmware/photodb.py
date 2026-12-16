"""The iPod's photo database (``<iPod>/Photos/Photo Database``) and its thumbnail files. Works on bytes only.

Unlike the ArtworkDB code, there is no real file to copy a layout from: the iPod this was written for has no photo
database. The layout (chunk names, header sizes, field positions, which constants are set) follows the public
description of the format kept by libgpod; the four thumbnail formats are the ones that description lists for the
iPod Video (1G/2G = 5th/5.5th generation). The chunk framing and string records were cross-checked against the
ArtworkDB of the owner's iPod, which uses the same structures and is known to work.

Status: Experimental. Nothing here has been tried on a real iPod yet. It is deliberately conservative:

* a database is only ever extended or reduced when it can be rebuilt byte for byte from its own contents (that
  is true for files this module wrote; databases written by iTunes are refused, never patched);
* thumbnails are appended to the ``.ithmb`` files and never moved, so every existing photo keeps working.

Layout (all numbers little-endian)::

    mhfd                                   root, header 0x84
      mhsd 1 -> mhli -> mhii*              the pictures (header 0x98)
                  mhii -> mhod(2) -> mhni -> mhod(3)   one per thumbnail format; mhod 3 is ":Thumbs:F1024_1.ithmb"
      mhsd 2 -> mhla -> mhba*              albums; one "Photo Library" album holds an mhia (id) per picture
      mhsd 3 -> mhlf -> mhif*              the thumbnail formats and their slot sizes
"""

from __future__ import annotations

import struct
import sys
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.apple_firmware.dbtree import DBTreeError

# format id -> (width, height, pixel layout); every pixel takes 2 bytes
FORMATS: dict[int, tuple[int, int, str]] = {
    1036: (50, 41, "rgb565"),     # small thumbnail
    1015: (130, 88, "rgb565"),    # list thumbnail
    1024: (320, 240, "rgb565"),   # full screen on the iPod Video
    1019: (720, 480, "uyvy"),     # TV out
}
ORDER = (1036, 1015, 1024, 1019)
MAX_ITHMB = 250_000_000  # a thumbnail file is closed at 256 MB in the original software; this code never starts a second one
LIBRARY_NAME = "Photo Library"
FIRST_ID = 0x40
PHOTOS_DIR = "Photos"
DB_NAME = "Photo Database"
THUMBS_DIR = "Thumbs"


class PhotoDBError(DBTreeError):
    """The photo database cannot be read or changed safely (message is safe to show)."""


@dataclass
class Photo:
    image_id: int
    orig_size: int
    slots: dict[int, int]  # format id -> byte offset of this picture's thumbnail in its .ithmb file


@dataclass
class PhotoDB:
    next_id: int = FIRST_ID + 1
    library_id: int = FIRST_ID
    photos: list[Photo] = field(default_factory=list)

    def library_members(self) -> list[int]:
        return [p.image_id for p in self.photos]


def thumb_name(fmt: int) -> str:
    return f"F{fmt}_1.ithmb"


def slot_size(fmt: int) -> int:
    w, h, _ = FORMATS[fmt]
    return w * h * 2


# ---------------------------------------------------------------------------------------------- building
def _header(tag: bytes, hlen: int, third: int) -> bytearray:
    h = bytearray(hlen)
    h[0:4] = tag
    struct.pack_into("<II", h, 4, hlen, third)
    return h


def _mhod_string(kind: int, text: str) -> bytes:
    """A string record: type 1 (album name, UTF-8) or type 3 (thumbnail file name, UTF-16LE)."""
    raw = text.encode("utf-8" if kind == 1 else "utf-16-le")
    pad = (-len(raw)) % 4
    h = _header(b"mhod", 24, 24 + 12 + len(raw) + pad)
    struct.pack_into("<H", h, 12, kind)
    h[15] = pad
    body = struct.pack("<IBBHI", len(raw), 1 if kind == 1 else 2, 0, 0, 0)
    return bytes(h) + body + raw + bytes(pad)


def _mhni(fmt: int, offset: int) -> bytes:
    w, h_, _ = FORMATS[fmt]
    size = w * h_ * 2
    child = _mhod_string(3, f":{THUMBS_DIR}:{thumb_name(fmt)}")
    h = _header(b"mhni", 0x4C, 0x4C + len(child))
    struct.pack_into("<IIII", h, 12, 1, fmt, offset, size)
    struct.pack_into("<HHHH", h, 28, 0, 0, h_, w)  # no padding: the picture already fills the slot
    struct.pack_into("<I", h, 40, size)  # the same value as at 24, as in the verified ArtworkDB
    return bytes(h) + child


def _mhod_thumb(fmt: int, offset: int) -> bytes:
    inner = _mhni(fmt, offset)
    h = _header(b"mhod", 24, 24 + len(inner))
    struct.pack_into("<H", h, 12, 2)
    return bytes(h) + inner


def _mhii(p: Photo) -> bytes:
    kids = b"".join(_mhod_thumb(f, p.slots[f]) for f in ORDER)
    h = _header(b"mhii", 0x98, 0x98 + len(kids))
    struct.pack_into("<II", h, 12, len(ORDER), p.image_id)
    struct.pack_into("<Q", h, 20, p.image_id + 2)  # "song id" of a picture is its id + 2
    struct.pack_into("<I", h, 48, p.orig_size)
    return bytes(h) + kids


def _mhsd(index: int, child: bytes) -> bytes:
    h = _header(b"mhsd", 0x60, 0x60 + len(child))
    struct.pack_into("<H", h, 12, index)
    return bytes(h) + child


def _list(tag: bytes, children: list[bytes]) -> bytes:
    return bytes(_header(tag, 0x5C, len(children))) + b"".join(children)


def _mhba(db: PhotoDB) -> bytes:
    name = _mhod_string(1, LIBRARY_NAME)
    items = []
    for image_id in db.library_members():
        ia = _header(b"mhia", 40, 40)
        struct.pack_into("<I", ia, 16, image_id)
        items.append(bytes(ia))
    kids = name + b"".join(items)
    h = _header(b"mhba", 0x94, 0x94 + len(kids))
    struct.pack_into("<III", h, 12, 1, len(items), db.library_id)
    h[30] = 1  # album type: the photo library
    return bytes(h) + kids


def _mhif(fmt: int) -> bytes:
    h = _header(b"mhif", 0x7C, 0x7C)
    struct.pack_into("<II", h, 16, fmt, slot_size(fmt))
    return bytes(h)


def build(db: PhotoDB) -> bytes:
    sections = [
        _mhsd(1, _list(b"mhli", [_mhii(p) for p in db.photos])),
        _mhsd(2, _list(b"mhla", [_mhba(db)])),
        _mhsd(3, _list(b"mhlf", [_mhif(f) for f in ORDER])),
    ]
    body = b"".join(sections)
    h = _header(b"mhfd", 0x84, 0x84 + len(body))
    struct.pack_into("<IIIII", h, 12, 0, 2, len(sections), 0, db.next_id)
    h[48] = 2
    return bytes(h) + body


# ---------------------------------------------------------------------------------------------- reading
def _u32(data: bytes, off: int) -> int:
    if off + 4 > len(data):
        raise PhotoDBError("the photo database is truncated")
    return struct.unpack_from("<I", data, off)[0]


def _chunk(data: bytes, pos: int, tag: bytes, end: int) -> tuple[int, int, int]:
    """(header length, third field, position after a chunk with a total length) - checks the tag and bounds."""
    if pos + 12 > end or data[pos:pos + 4] != tag:
        raise PhotoDBError(f"expected '{tag.decode()}' in the photo database")
    hlen, third = _u32(data, pos + 4), _u32(data, pos + 8)
    if hlen < 12 or pos + hlen > end:
        raise PhotoDBError("bad header length in the photo database")
    return hlen, third, pos + third


def parse(data: bytes) -> PhotoDB:
    """Read a photo database. Only the structure PodBridge writes is understood; anything else raises."""
    hlen, total, end = _chunk(data, 0, b"mhfd", len(data))
    if total != len(data) or _u32(data, 20) != 3:
        raise PhotoDBError("the photo database does not have the expected layout")
    db = PhotoDB(next_id=_u32(data, 28))
    pos = hlen
    seen = []
    while pos < end:
        shlen, stotal, send = _chunk(data, pos, b"mhsd", end)
        index = struct.unpack_from("<H", data, pos + 12)[0]
        seen.append(index)
        inner = pos + shlen
        if index == 1:
            _parse_images(data, inner, send, db)
        elif index == 2:
            _parse_albums(data, inner, send, db)
        elif index == 3:
            pass  # the format list is rebuilt, and compared when the whole file is checked
        else:
            raise PhotoDBError("the photo database has an unknown section")
        pos = send
    if seen != [1, 2, 3]:
        raise PhotoDBError("the photo database does not have the expected sections")
    return db


def _parse_images(data: bytes, pos: int, end: int, db: PhotoDB) -> None:
    if data[pos:pos + 4] != b"mhli":
        raise PhotoDBError("the photo database has no image list")
    lhlen, count = _u32(data, pos + 4), _u32(data, pos + 8)
    pos += lhlen
    for _ in range(count):
        hlen, total, nxt = _chunk(data, pos, b"mhii", end)
        image_id, orig = _u32(data, pos + 16), _u32(data, pos + 48)
        slots: dict[int, int] = {}
        cur = pos + hlen
        while cur < nxt:
            mhlen, mtotal, mnxt = _chunk(data, cur, b"mhod", nxt)
            if struct.unpack_from("<H", data, cur + 12)[0] == 2 and data[cur + mhlen:cur + mhlen + 4] == b"mhni":
                ni = cur + mhlen
                slots[_u32(data, ni + 16)] = _u32(data, ni + 20)
            cur = mnxt
        if set(slots) != set(ORDER):
            raise PhotoDBError("a picture uses thumbnail formats PodBridge has not verified")
        db.photos.append(Photo(image_id, orig, slots))
        pos = nxt
    if pos != end:
        raise PhotoDBError("unexpected bytes in the photo database")


def _parse_albums(data: bytes, pos: int, end: int, db: PhotoDB) -> None:
    if data[pos:pos + 4] != b"mhla":
        raise PhotoDBError("the photo database has no album list")
    lhlen, count = _u32(data, pos + 4), _u32(data, pos + 8)
    if count != 1:
        raise PhotoDBError("the photo database has albums PodBridge did not create")
    pos += lhlen
    _hlen, _total, nxt = _chunk(data, pos, b"mhba", end)
    db.library_id = _u32(data, pos + 20)


def check_roundtrip(data: bytes) -> PhotoDB:
    """Parse and rebuild; only a file that rebuilds to exactly the same bytes may be changed."""
    db = parse(data)
    if build(db) != data:
        raise PhotoDBError("the photo database was not written by PodBridge, so it is left alone")
    return db


# ---------------------------------------------------------------------------------------------- pictures
def _load(source) -> "Image.Image":  # noqa: F821 - Pillow is imported lazily
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(source))
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (0, 0, 0))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    return im.convert("RGB")


def _fit(im, width: int, height: int):
    """The picture scaled to fit in width x height, centred on black (no cropping)."""
    from PIL import Image

    scale = min(width / im.width, height / im.height)
    new = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    canvas.paste(im.resize(new, Image.Resampling.LANCZOS), ((width - new[0]) // 2, (height - new[1]) // 2))
    return canvas


def pack_rgb565_le(im) -> bytes:
    raw = im.tobytes()
    r, g, b = raw[0::3], raw[1::3], raw[2::3]
    out = array("H", [((a >> 3) << 11) | ((c >> 2) << 5) | (d >> 3) for a, c, d in zip(r, g, b)])
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def pack_uyvy_interlaced(im) -> bytes:
    """UYVY 4:2:2 for the TV output: the even lines first, then the odd lines."""
    w, h = im.size
    ycc = im.convert("YCbCr").tobytes()
    y, cb, cr = ycc[0::3], ycc[1::3], ycc[2::3]
    rows = []
    for row in range(h):
        s = row * w
        line = bytearray(w * 2)
        line[0::4] = bytes((cb[s + 2 * i] + cb[s + 2 * i + 1]) // 2 for i in range(w // 2))
        line[1::4] = y[s:s + w:2]
        line[2::4] = bytes((cr[s + 2 * i] + cr[s + 2 * i + 1]) // 2 for i in range(w // 2))
        line[3::4] = y[s + 1:s + w:2]
        rows.append(bytes(line))
    return b"".join(rows[0::2]) + b"".join(rows[1::2])


def make_thumbs(source) -> dict[int, bytes]:
    """The four thumbnails of one picture (source: a path or a file object)."""
    im = _load(source)
    out = {}
    for fmt in ORDER:
        w, h, kind = FORMATS[fmt]
        fitted = _fit(im, w, h)
        out[fmt] = pack_rgb565_le(fitted) if kind == "rgb565" else pack_uyvy_interlaced(fitted)
        if len(out[fmt]) != slot_size(fmt):
            raise PhotoDBError("a thumbnail has the wrong size")
    return out


# ---------------------------------------------------------------------------------------------- editing
@dataclass
class PhotoPlan:
    db: bytes
    ithmb: dict[int, bytes]
    image_ids: list[int]


def check_files(db: PhotoDB, ithmb: dict[int, bytes]) -> None:
    """Every slot the database points at must lie inside its thumbnail file."""
    for fmt in ORDER:
        data = ithmb.get(fmt, b"")
        if len(data) % slot_size(fmt):
            raise PhotoDBError(f"the thumbnail file for format {fmt} has an unexpected size")
        if len(data) > MAX_ITHMB:
            raise PhotoDBError("the thumbnail files are full")
        for p in db.photos:
            if p.slots[fmt] + slot_size(fmt) > len(data):
                raise PhotoDBError(f"the thumbnail file for format {fmt} is shorter than the database says")


def add_photos(existing: bytes | None, ithmb: dict[int, bytes], pictures: list[tuple[int, dict[int, bytes]]]) -> PhotoPlan:
    """Add pictures (``(original size, thumbnails)`` each) to an existing database or start a new one."""
    if existing is None:
        if any(ithmb.get(f) for f in ORDER):
            raise PhotoDBError("the iPod has thumbnail files but no photo database; they are left alone")
        db = PhotoDB()
        files = {f: bytearray() for f in ORDER}
    else:
        db = check_roundtrip(existing)
        check_files(db, ithmb)
        files = {f: bytearray(ithmb.get(f, b"")) for f in ORDER}
    ids = []
    for orig, thumbs in pictures:
        slots = {}
        for fmt in ORDER:
            slots[fmt] = len(files[fmt])
            files[fmt] += thumbs[fmt]
        db.photos.append(Photo(db.next_id, orig, slots))
        ids.append(db.next_id)
        db.next_id += 1
    out_files = {f: bytes(d) for f, d in files.items()}
    new = build(db)
    check_files(check_roundtrip(new), out_files)
    return PhotoPlan(new, out_files, ids)


def remove_photos(existing: bytes, image_ids: set[int]) -> bytes:
    """The database without these pictures. Their thumbnail slots stay in the files, unused; ids are not reused."""
    db = check_roundtrip(existing)
    db.photos = [p for p in db.photos if p.image_id not in image_ids]
    out = build(db)
    check_roundtrip(out)
    return out


def read_files(folder: Path) -> tuple[bytes | None, dict[int, bytes]]:
    """(database bytes or None, thumbnail files that exist) from a ``Photos`` folder."""
    try:
        db = (folder / DB_NAME).read_bytes()
    except FileNotFoundError:
        db = None
    files = {}
    for fmt in ORDER:
        try:
            files[fmt] = (folder / THUMBS_DIR / thumb_name(fmt)).read_bytes()
        except FileNotFoundError:
            pass
    return db, files
