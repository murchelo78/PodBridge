"""CUE sheet parsing (with legacy-encoding detection) and lossless splitting into tracks."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from charset_normalizer import from_bytes

from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import CancelToken
from podbridge.transfer_queue.paths import sanitize_component

log = logging.getLogger(__name__)


@dataclass
class CueTrack:
    number: int
    title: str | None = None
    performer: str | None = None
    start: float = 0.0  # seconds from the start of the image


@dataclass
class CueSheet:
    path: Path
    encoding: str
    audio_file: str | None = None
    title: str | None = None
    performer: str | None = None
    date: str | None = None
    genre: str | None = None
    tracks: list[CueTrack] = field(default_factory=list)
    file_count: int = 0

    @property
    def is_single_image(self) -> bool:
        return self.file_count == 1 and len(self.tracks) >= 2


def decode_cue(data: bytes) -> tuple[str, str]:
    """Return (text, encoding). Handles UTF-8/16 BOMs, then detects Windows-1250/1251/etc."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace"), "utf-8"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace"), "utf-16"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    guess = _legacy_guess(data)
    if guess is not None:
        return data.decode(guess), guess
    best = from_bytes(data).best()
    if best is not None:
        return str(best), best.encoding
    return data.decode("cp1252", errors="replace"), "cp1252"


def _legacy_guess(data: bytes) -> str | None:
    """Short CUE sheets defeat statistical detectors; decide between the encodings we expect
    (Windows-1252/1250/1251) by checking which one turns every high byte into a letter.

    Cyrillic text has most letters as high bytes, Central-European text only a few of them.
    """
    tokens = [t for t in re.split(rb"[\s\"]+", data) if any(b >= 0x80 for b in t)]
    if not tokens:
        return None
    # share of high bytes inside the words that contain any: ~100% for Cyrillic, ~10-30% for Polish
    share = sum(sum(1 for b in t if b >= 0x80) / len(t) for t in tokens) / len(tokens)
    if share > 0.6:
        try:
            text = data.decode("cp1251")
        except UnicodeDecodeError:
            return None
        non_ascii = [c for c in text if ord(c) > 127]
        if non_ascii and all(c.isalpha() for c in non_ascii):
            return "cp1251"
        return None
    for enc in ("cp1252", "cp1250"):  # ties go to cp1252
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if all(c.isalpha() for c in text if ord(c) > 127):
            return enc
    return None


_QUOTED = re.compile(r'^\s*(\w+)\s+"?(.*?)"?\s*$')


def _time_to_seconds(text: str) -> float:
    m, s, f = (int(x) for x in text.split(":"))
    return m * 60 + s + f / 75.0  # CUE frames: 75 per second


def parse_cue(path: Path) -> CueSheet:
    text, encoding = decode_cue(path.read_bytes())
    sheet = CueSheet(path=path, encoding=encoding)
    current: CueTrack | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("FILE "):
            sheet.file_count += 1
            if sheet.audio_file is None:
                m = re.match(r'^FILE\s+"(.+)"\s+\w+\s*$', line, re.I) or re.match(r"^FILE\s+(\S+)\s+\w+\s*$", line, re.I)
                sheet.audio_file = m.group(1) if m else None
        elif upper.startswith("TRACK "):
            parts = line.split()
            try:
                current = CueTrack(number=int(parts[1]))
            except (IndexError, ValueError):
                current = None
                continue
            if len(parts) > 2 and parts[2].upper() != "AUDIO":
                current = None  # data tracks are ignored
                continue
            sheet.tracks.append(current)
        elif upper.startswith("INDEX 01") and current is not None:
            try:
                current.start = _time_to_seconds(line.split()[2])
            except (IndexError, ValueError):
                pass
        elif upper.startswith(("TITLE ", "PERFORMER ")):
            m = _QUOTED.match(line)
            if not m:
                continue
            key, value = m.group(1).upper(), m.group(2).strip()
            target = current if current is not None else sheet
            setattr(target, key.lower(), value or None)
        elif upper.startswith("REM DATE ") and current is None:
            sheet.date = line.split(None, 2)[2].strip('"')
        elif upper.startswith("REM GENRE ") and current is None:
            sheet.genre = line.split(None, 2)[2].strip('"')
    return sheet


def resolve_audio(sheet: CueSheet) -> Path | None:
    """The image file the sheet points to.

    Matches the FILE name case-insensitively; CUE sheets very often name ``.wav``/``.ape`` while the
    folder holds ``.flac``, so fall back to the same stem with another audio extension, then to the
    only audio file in the folder.
    """
    folder = sheet.path.parent
    try:
        children = [c for c in folder.iterdir() if c.is_file()]
    except OSError:
        return None
    audio_exts = {".flac", ".wav", ".ape", ".wv", ".m4a", ".mp3", ".ogg", ".opus", ".aif", ".aiff", ".tak", ".alac"}
    if sheet.audio_file:
        name = Path(sheet.audio_file.replace("\\", "/")).name
        for child in children:
            if child.name.lower() == name.lower():
                return child
        stem = Path(name).stem.lower()
        for child in children:
            if child.stem.lower() == stem and child.suffix.lower() in audio_exts:
                return child
    for child in children:
        if child.stem.lower() == sheet.path.stem.lower() and child.suffix.lower() in audio_exts:
            return child
    audio = [c for c in children if c.suffix.lower() in audio_exts]
    return audio[0] if len(audio) == 1 else None


def split_cue(sheet: CueSheet, audio: Path, out_dir: Path, cancel: CancelToken,
              progress: Callable[[int, int, str], None] | None = None) -> list[Path]:
    """Cut the image into FLAC tracks (lossless re-encode) with tags from the sheet."""
    tool = ffmpeg.require()
    total_len = ffmpeg.probe_duration(audio)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    tracks = sorted(sheet.tracks, key=lambda t: t.number)
    for i, track in enumerate(tracks):
        cancel.raise_if_cancelled()
        end = tracks[i + 1].start if i + 1 < len(tracks) else total_len
        title = track.title or f"Track {track.number:02d}"
        if progress:
            progress(i + 1, len(tracks), title)
        name = f"{track.number:02d} - {sanitize_component(title, 'Track')}.flac"
        dst = out_dir / name
        cmd: list[str | Path] = [tool, "-nostdin", "-v", "error", "-y", "-i", audio, "-ss", f"{track.start:.4f}"]
        if end is not None:
            cmd += ["-to", f"{end:.4f}"]
        cmd += ["-map", "0:a:0", "-map_metadata", "-1", "-c:a", "flac",
                "-metadata", f"title={title}",
                "-metadata", f"artist={track.performer or sheet.performer or ''}",
                "-metadata", f"albumartist={sheet.performer or track.performer or ''}",
                "-metadata", f"album={sheet.title or ''}",
                "-metadata", f"track={track.number}/{len(tracks)}"]
        if sheet.date:
            cmd += ["-metadata", f"date={sheet.date}"]
        if sheet.genre:
            cmd += ["-metadata", f"genre={sheet.genre}"]
        cmd.append(dst)
        ffmpeg.run(cmd, cancel)
        outputs.append(dst)
    return outputs


def utf8_cue_bytes(sheet: CueSheet, new_audio_name: str) -> bytes:
    """Re-encode the sheet as UTF-8 (no BOM) and point its FILE line at ``new_audio_name``."""
    text, _ = decode_cue(sheet.path.read_bytes())
    seen = False

    def repl(match: re.Match[str]) -> str:
        nonlocal seen
        if seen:
            return match.group(0)
        seen = True
        return f'FILE "{new_audio_name}" {match.group(2)}'

    text = re.sub(r'^FILE\s+("?.+?"?)\s+(\w+)\s*$', repl, text, count=0, flags=re.M | re.I)
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
