"""Read-only iTunesDB parser (iPod_Control/iTunes/iTunesDB). Qt-free. Never writes.

Based on the publicly documented layout (libgpod / iPodLinux wiki): little-endian chunks 'mhbd' > 'mhsd' >
{'mhlt' > 'mhit' tracks, 'mhlp' > 'mhyp' playlists > 'mhip' items}, each with 'mhod' string objects.
Every read is bounds-checked: a damaged or unknown-version file raises ITunesDBError instead of misreading.
Status: Experimental (verified on one real iPod Video 5G file; other generations untested).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo

MAX_DB_BYTES = 256 * 1024 * 1024
_MAC_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)

# mhod string types
_STRING_FIELDS = {1: "title", 2: "location", 3: "album", 4: "artist", 5: "genre", 6: "filetype_desc",
                  8: "comment", 12: "composer", 13: "grouping", 22: "album_artist"}


class ITunesDBError(ValueError):
    """The file is not a readable iTunesDB (message is safe to show to the user)."""


@dataclass
class AppleTrack:
    id: int
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    location: str = ""  # ":iPod_Control:Music:F00:ABCD.m4a"
    filetype: str = ""  # "MP3 ", "M4A " ...
    size: int = 0
    length_ms: int = 0
    track_no: int = 0
    year: int = 0
    bitrate_kbps: int = 0
    sample_rate: int = 0
    disc_no: int = 0
    rating: int = 0  # 0-100 (stars x 20)
    play_count: int = 0
    last_played: datetime | None = None
    date_added: datetime | None = None
    compilation: bool = False
    media_type: int = 1  # 1 = audio, 2 = movie (video), others: podcast, audiobook, TV show ...

    @property
    def display_title(self) -> str:
        return self.title or self.location.rpartition(":")[2] or f"#{self.id}"

    @property
    def is_video(self) -> bool:
        return self.media_type in (2, 0x20, 0x40)  # movie, music video, TV show

    def file_path(self, mount: Path) -> Path | None:
        """Where the audio file should be on the device volume (None when the location is empty/odd)."""
        parts = [p for p in self.location.split(":") if p]
        if not parts or any(p in (".", "..") for p in parts):
            return None
        return mount.joinpath(*parts)


@dataclass
class ApplePlaylist:
    title: str
    is_master: bool
    track_ids: list[int] = field(default_factory=list)


@dataclass
class AppleDB:
    version: int
    tracks: list[AppleTrack]
    playlists: list[ApplePlaylist]

    def track_by_id(self) -> dict[int, AppleTrack]:
        return {t.id: t for t in self.tracks}


def _mac_time(value: int) -> datetime | None:
    if value <= 0:
        return None
    try:
        return _MAC_EPOCH + timedelta(seconds=value)
    except OverflowError:
        return None


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.d = data

    def u32(self, pos: int) -> int:
        if pos < 0 or pos + 4 > len(self.d):
            raise ITunesDBError("iTunesDB is truncated or damaged")
        return struct.unpack_from("<I", self.d, pos)[0]

    def u16(self, pos: int) -> int:
        if pos < 0 or pos + 2 > len(self.d):
            raise ITunesDBError("iTunesDB is truncated or damaged")
        return struct.unpack_from("<H", self.d, pos)[0]

    def u8(self, pos: int) -> int:
        if pos < 0 or pos >= len(self.d):
            raise ITunesDBError("iTunesDB is truncated or damaged")
        return self.d[pos]

    def chunk(self, pos: int, tag: bytes, is_list: bool = False) -> tuple[int, int]:
        """Validate a chunk at ``pos``; returns (header_len, total_len). List chunks (mhlt/mhlp) store the
        number of children where other chunks store their total length."""
        if self.d[pos:pos + 4] != tag:
            raise ITunesDBError(f"expected {tag.decode()} at {pos}")
        hlen, total = self.u32(pos + 4), self.u32(pos + 8)
        if is_list:
            if hlen < 12 or pos + hlen > len(self.d):
                raise ITunesDBError("iTunesDB chunk lengths are inconsistent")
            return hlen, total
        if hlen < 12 or total < hlen or pos + total > len(self.d):
            raise ITunesDBError("iTunesDB chunk lengths are inconsistent")
        return hlen, total


def _mhod(r: _Reader, pos: int) -> tuple[int, str | None, int]:
    """Parse one mhod. Returns (type, string or None, total_len)."""
    hlen, total = r.chunk(pos, b"mhod")
    kind = r.u32(pos + 12)
    text = None
    if kind in _STRING_FIELDS:
        enc = r.u32(pos + 24)
        n = r.u32(pos + 28)
        raw = r.d[pos + 40: pos + 40 + n]
        if len(raw) < n:
            raise ITunesDBError("string runs past the end of the file")
        text = raw.decode("utf-16-le" if enc != 2 else "utf-8", errors="replace")
    return kind, text, total


def _parse_track(r: _Reader, pos: int) -> tuple[AppleTrack, int]:
    hlen, total = r.chunk(pos, b"mhit")
    n_mhod = r.u32(pos + 12)
    t = AppleTrack(id=r.u32(pos + 16))
    ft = r.d[pos + 24: pos + 28][::-1].decode("latin-1", errors="replace")
    t.filetype = ft
    t.compilation = bool(r.u8(pos + 30))
    t.rating = r.u8(pos + 31)
    t.size = r.u32(pos + 36)
    t.length_ms = r.u32(pos + 40)
    t.track_no = r.u32(pos + 44)
    t.year = r.u32(pos + 52)
    t.bitrate_kbps = r.u32(pos + 56)
    t.sample_rate = r.u16(pos + 62)
    t.play_count = r.u32(pos + 80)
    t.last_played = _mac_time(r.u32(pos + 88))
    t.disc_no = r.u32(pos + 92)
    t.date_added = _mac_time(r.u32(pos + 104))
    if hlen >= 0xD4:
        t.media_type = r.u32(pos + 0xD0)
    cur = pos + hlen
    for _ in range(n_mhod):
        if cur >= pos + total:
            break
        kind, text, mlen = _mhod(r, cur)
        if text is not None:
            setattr(t, _STRING_FIELDS[kind], text)
        cur += mlen
    return t, total


def _parse_playlists(r: _Reader, pos: int) -> list[ApplePlaylist]:
    hlen, count = r.chunk(pos, b"mhlp", is_list=True)  # for list chunks the 3rd field is the child count
    out: list[ApplePlaylist] = []
    cur = pos + hlen
    for _ in range(count):
        yh, yt = r.chunk(cur, b"mhyp")
        n_mhod, n_items = r.u32(cur + 12), r.u32(cur + 16)
        pl = ApplePlaylist("", bool(r.u8(cur + 20)))
        p = cur + yh
        for _ in range(n_mhod):
            kind, text, mlen = _mhod(r, p)
            if kind == 1 and text is not None:
                pl.title = text
            p += mlen
        for _ in range(n_items):
            ih, it = r.chunk(p, b"mhip")
            pl.track_ids.append(r.u32(p + 24))
            p += it
        out.append(pl)
        cur += yt
    return out


def parse_itunesdb(data: bytes) -> AppleDB:
    r = _Reader(data)
    if data[:4] != b"mhbd":
        raise ITunesDBError("not an iTunesDB (missing 'mhbd' header)")
    hlen = r.u32(4)
    total = r.u32(8)
    if total > len(data) or hlen < 24:
        raise ITunesDBError("iTunesDB is truncated or damaged")
    version = r.u32(16)
    children = r.u32(20)
    tracks: list[AppleTrack] = []
    playlists: list[ApplePlaylist] = []
    pos = hlen
    for _ in range(children):
        if pos + 16 > total:
            break
        sh, st = r.chunk(pos, b"mhsd")
        kind = r.u32(pos + 12)
        body = pos + sh
        if kind == 1 and data[body:body + 4] == b"mhlt":
            lh, n_tracks = r.chunk(body, b"mhlt", is_list=True)
            cur = body + lh
            for _ in range(n_tracks):
                track, tlen = _parse_track(r, cur)
                tracks.append(track)
                cur += tlen
        elif kind == 2 and data[body:body + 4] == b"mhlp":
            playlists = _parse_playlists(r, body)
        pos += st
    return AppleDB(version, tracks, playlists)


def itunesdb_path(device: DeviceInfo) -> Path:
    return device.mount_point / "iPod_Control" / "iTunes" / "iTunesDB"


def read_itunesdb(device: DeviceInfo) -> AppleDB:
    """Parse the device's iTunesDB. The file is only read."""
    path = itunesdb_path(device)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ITunesDBError("no iTunesDB on this iPod") from exc
    if size > MAX_DB_BYTES:
        raise ITunesDBError("iTunesDB is unexpectedly large")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ITunesDBError(f"cannot read iTunesDB: {exc}") from exc
    return parse_itunesdb(data)
