"""Write a small set of tags into an audio file with Mutagen.

Only ever called on a working copy that is about to be sent to the iPod; source files are untouched.
Supported: MP3 (ID3v2), FLAC, Ogg Vorbis, M4A/AAC. Other containers are reported, not guessed at.
"""

from __future__ import annotations

from pathlib import Path

from mutagen.flac import FLAC
from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TXXX, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggvorbis import OggVorbis

# Canonical keys accepted by write_tags.
TEXT_KEYS = ("title", "artist", "albumartist", "album", "date", "genre")
RG_KEYS = ("replaygain_track_gain", "replaygain_track_peak", "replaygain_album_gain", "replaygain_album_peak")
SUPPORTED = frozenset({".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".mp4"})
_MP4_TEXT = {"title": "\xa9nam", "artist": "\xa9ART", "albumartist": "aART", "album": "\xa9alb",
             "date": "\xa9day", "genre": "\xa9gen"}


class TagWriteUnsupported(Exception):
    pass


def can_write(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED


def has_replaygain(path: Path) -> bool:
    """True if the file already carries a track gain tag (then PodBridge leaves it alone)."""
    try:
        ext = path.suffix.lower()
        if ext == ".mp3":
            return any(f.upper().startswith("TXXX:REPLAYGAIN_TRACK_GAIN") for f in ID3(path))
        if ext == ".flac":
            return bool(FLAC(path).get("replaygain_track_gain"))
        if ext in (".ogg", ".oga"):
            return bool(OggVorbis(path).get("replaygain_track_gain"))
        if ext in (".m4a", ".aac", ".mp4"):
            return any(k.lower().endswith("replaygain_track_gain") for k in (MP4(path).tags or {}))
    except Exception:
        return False
    return False


def write_tags(path: Path, tags: dict[str, str]) -> None:
    tags = {k: v for k, v in tags.items() if v not in (None, "")}
    if not tags:
        return
    ext = path.suffix.lower()
    if ext == ".mp3":
        try:
            id3 = ID3(path)
        except ID3NoHeaderError:
            id3 = ID3()
        frames = {"title": TIT2, "artist": TPE1, "albumartist": TPE2, "album": TALB, "date": TDRC, "genre": TCON}
        for key, frame in frames.items():
            if key in tags:
                id3.setall(frame.__name__, [frame(encoding=3, text=[tags[key]])])
        for key in RG_KEYS:
            if key in tags:
                id3.delall(f"TXXX:{key.upper()}")
                id3.add(TXXX(encoding=3, desc=key.upper(), text=[tags[key]]))
        id3.save(path, v2_version=3)
    elif ext in (".flac", ".ogg", ".oga"):
        audio = FLAC(path) if ext == ".flac" else OggVorbis(path)
        for key, value in tags.items():
            audio[key] = [value]
        audio.save()
    elif ext in (".m4a", ".aac", ".mp4"):
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        for key, atom in _MP4_TEXT.items():
            if key in tags:
                audio.tags[atom] = [tags[key]]
        for key in RG_KEYS:
            if key in tags:
                audio.tags[f"----:com.apple.iTunes:{key}"] = [MP4FreeForm(tags[key].encode("utf-8"))]
        audio.save()
    else:
        raise TagWriteUnsupported(ext)
