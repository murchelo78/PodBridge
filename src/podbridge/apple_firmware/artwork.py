"""Add cover art to an iPod's ArtworkDB (works on in-memory bytes; nothing here touches a device).

Method, as in ``dbadd``: a new image entry (``mhii``) is cloned from a real one in the same database, so every
header field this project does not understand keeps a value the firmware already accepted. Only the fields
that differ between the images of the verified database are rewritten: the image id, the id of the track the
image belongs to, the size of the source picture and the position of each thumbnail inside its ``.ithmb`` file.

Thumbnails are raw RGB565 little-endian pixels, one slot per image, appended to the end of the ``.ithmb``
files, so existing images are never rewritten. Every image gets its own slots (nothing is shared).

Status: Experimental. The layout was read from the ArtworkDB of one iPod Video 5G (formats 1028 = 100x100 and
1029 = 200x200) and decoded successfully; writing it must be tried on the real iPod, after a backup, before it
is called Tested. Other layouts are refused rather than guessed.
"""

from __future__ import annotations

import copy
import io
import struct
from dataclasses import dataclass

from podbridge.apple_firmware.dbtree import Chunk, DBTreeError, parse_artwork_tree, serialize_tree, validate_tree

# format id -> (width, height); 2 bytes per pixel, RGB565 little-endian (checked by decoding the real files)
FORMATS: dict[int, tuple[int, int]] = {1028: (100, 100), 1029: (200, 200)}
O_IMAGE_ID, O_TRACK_DBID, O_SOURCE_SIZE = 0x10, 0x14, 0x30
O_NEXT_ID = 0x1C  # in the mhfd header
# inside the mhni that sits in the body of a type-2 mhod
N_FORMAT, N_OFFSET, N_SIZE = 16, 20, 24


class ArtworkError(DBTreeError):
    """The artwork database cannot be extended safely (message is safe to show)."""


@dataclass
class ArtResult:
    db: bytes
    ithmb: dict[int, bytes]
    image_ids: list[int]  # one per requested cover, in order


def _u32(buf, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _images(root: Chunk) -> list[Chunk]:
    for section in root.children:
        if section.children and section.children[0].tag == b"mhli":
            return section.children[0].children
    raise ArtworkError("the ArtworkDB has no image list")


def _thumb_mhods(image: Chunk) -> dict[int, Chunk]:
    out: dict[int, Chunk] = {}
    for m in image.children:
        if m.tag == b"mhod" and _u32(m.header, 12) == 2 and len(m.body) >= N_SIZE + 4 and m.body[:4] == b"mhni":
            out[_u32(m.body, N_FORMAT)] = m
    return out


def check_artwork_writable(db: bytes, ithmb: dict[int, bytes]) -> Chunk:
    """Parse and verify the database; return its tree, or raise ArtworkError."""
    try:
        root = parse_artwork_tree(db)
    except DBTreeError as exc:
        raise ArtworkError(str(exc)) from exc
    problems = validate_tree(root)
    if problems:
        raise ArtworkError("the ArtworkDB is inconsistent: " + "; ".join(problems[:2]))
    images = _images(root)
    if not images:
        raise ArtworkError("the ArtworkDB has no image to use as a template")
    for fmt in FORMATS:
        if fmt not in ithmb:
            raise ArtworkError(f"the thumbnail file for format {fmt} is missing")
    for image in images:
        mh = _thumb_mhods(image)
        if set(mh) != set(FORMATS):
            raise ArtworkError("an image uses thumbnail formats this project has not verified")
        for fmt, m in mh.items():
            w, h = FORMATS[fmt]
            size = _u32(m.body, N_SIZE)
            if size != w * h * 2:
                raise ArtworkError(f"thumbnail format {fmt} has an unexpected size")
            if _u32(m.body, N_OFFSET) + size > len(ithmb[fmt]):
                raise ArtworkError(f"thumbnail file for format {fmt} is shorter than the database says")
    for fmt, (w, h) in FORMATS.items():
        if len(ithmb[fmt]) % (w * h * 2):
            raise ArtworkError(f"thumbnail file for format {fmt} has an unexpected size")
    return root


def rgb565_le(jpeg_or_png: bytes, width: int, height: int) -> bytes:
    """The picture scaled to fit into width x height (black bars if not square), as RGB565 little-endian."""
    from PIL import Image

    img = Image.open(io.BytesIO(jpeg_or_png))
    img.load()
    img = img.convert("RGB")
    scale = min(width / img.width, height / img.height)
    new = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    img = img.resize(new, Image.LANCZOS)
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    canvas.paste(img, ((width - new[0]) // 2, (height - new[1]) // 2))
    raw = canvas.tobytes()
    out = bytearray(width * height * 2)
    for i in range(width * height):
        r, g, b = raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]
        struct.pack_into("<H", out, 2 * i, ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
    return bytes(out)


def add_covers(db: bytes, ithmb: dict[int, bytes], covers: list[tuple[bytes, bytes]]) -> ArtResult:
    """Add one image per ``(track_dbid_8_bytes, picture_bytes)``; returns the new files and the new image ids."""
    root = check_artwork_writable(db, ithmb)
    images = _images(root)
    template = images[0]
    next_id = max(_u32(root.header, O_NEXT_ID), max(_u32(i.header, O_IMAGE_ID) for i in images) + 1)
    files = {fmt: bytearray(data) for fmt, data in ithmb.items()}
    ids: list[int] = []
    for dbid, picture in covers:
        if len(dbid) != 8:
            raise ArtworkError("a track id must be 8 bytes")
        thumbs = {fmt: rgb565_le(picture, *FORMATS[fmt]) for fmt in FORMATS}  # fail before changing anything
        entry = copy.deepcopy(template)
        struct.pack_into("<I", entry.header, O_IMAGE_ID, next_id)
        entry.header[O_TRACK_DBID:O_TRACK_DBID + 8] = dbid
        struct.pack_into("<I", entry.header, O_SOURCE_SIZE, len(picture))
        for fmt, m in _thumb_mhods(entry).items():
            body = bytearray(m.body)
            struct.pack_into("<I", body, N_OFFSET, len(files[fmt]))
            m.body = bytes(body)
            files[fmt] += thumbs[fmt]
        images.append(entry)
        ids.append(next_id)
        next_id += 1
    struct.pack_into("<I", root.header, O_NEXT_ID, next_id)
    new_db = serialize_tree(root)
    check_artwork_writable(new_db, {f: bytes(d) for f, d in files.items()})  # the result must verify too
    return ArtResult(new_db, {f: bytes(d) for f, d in files.items()}, ids)


def image_ids_in_use(db: bytes) -> dict[bytes, int]:
    """track dbid -> image id for every image already in the database."""
    root = parse_artwork_tree(db)
    return {bytes(i.header[O_TRACK_DBID:O_TRACK_DBID + 8]): _u32(i.header, O_IMAGE_ID) for i in _images(root)}


def decode_thumbnail(data: bytes, fmt: int, offset: int):
    """Pillow image of one stored thumbnail (used by tests and checks)."""
    from PIL import Image

    w, h = FORMATS[fmt]
    chunk = data[offset:offset + w * h * 2]
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            v = struct.unpack_from("<H", chunk, (y * w + x) * 2)[0]
            px[x, y] = (((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31)
    return img


def link_tracks(itunesdb_root: Chunk, links: dict[bytes, int], existing_image_ids: set[int]) -> int:
    """Point tracks at their images in the iTunesDB tree (in place); return how many stale links were cleared.

    ``links`` maps a track's 8-byte dbid to its image id. ``existing_image_ids`` are the ids of the images that
    were in the ArtworkDB BEFORE this run's new ones. Any other track whose stored id is not among them is reset
    to 0: a leftover number (for example 108) would otherwise start showing a newly added image on a track it
    does not belong to.
    """
    from podbridge.apple_firmware.dbadd import O_ART_ID, O_DBID

    cleared = 0
    for t in itunesdb_root.find(b"mhit"):
        dbid = bytes(t.header[O_DBID:O_DBID + 8])
        if dbid in links:
            struct.pack_into("<I", t.header, O_ART_ID, links[dbid])
        elif _u32(t.header, O_ART_ID) not in existing_image_ids and _u32(t.header, O_ART_ID) != 0:
            struct.pack_into("<I", t.header, O_ART_ID, 0)
            cleared += 1
    return cleared


def remove_images(db: bytes, image_ids: set[int]) -> bytes:
    """The ArtworkDB without these images. Their thumbnail slots stay in the ``.ithmb`` files unused (nothing is
    moved, so every other image keeps working); image ids are never reused."""
    root = parse_artwork_tree(db)
    for section in root.children:
        if section.children and section.children[0].tag == b"mhli":
            lst = section.children[0]
            lst.children = [i for i in lst.children if _u32(i.header, O_IMAGE_ID) not in image_ids]
    out = serialize_tree(root)
    if validate_tree(parse_artwork_tree(out)):
        raise ArtworkError("the ArtworkDB would be inconsistent; nothing was changed")
    return out
