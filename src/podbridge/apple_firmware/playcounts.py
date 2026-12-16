"""The iPod's ``Play Counts`` file: one fixed-size entry per track, in the order of the track list.

The firmware writes it while you listen. Because an entry belongs to a track only by its position, removing a
track from the database means removing its entry too, or every later track would inherit the wrong numbers.

Status: Experimental. The layout (``mhdp`` header, 28-byte entries) was read from one iPod Video 5G.
"""

from __future__ import annotations

import struct

from podbridge.apple_firmware.dbtree import DBTreeError


class PlayCountsError(DBTreeError):
    """The file does not look like the layout this module knows."""


def drop_entries(data: bytes, positions: list[int]) -> bytes:
    """``data`` without the entries at these track-list positions (positions past the last entry are ignored)."""
    if data[:4] != b"mhdp" or len(data) < 16:
        raise PlayCountsError("not a Play Counts file")
    header_len, entry_len, count = struct.unpack_from("<III", data, 4)
    if header_len < 16 or entry_len < 12 or header_len + entry_len * count != len(data):
        raise PlayCountsError("the Play Counts file has an unexpected size")
    gone = set(positions)
    kept = [data[header_len + i * entry_len:header_len + (i + 1) * entry_len] for i in range(count) if i not in gone]
    head = bytearray(data[:header_len])
    struct.pack_into("<I", head, 12, len(kept))
    return bytes(head) + b"".join(kept)
