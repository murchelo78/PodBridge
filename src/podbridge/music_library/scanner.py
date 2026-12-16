"""Scan files/folders, classify them and group tracks into albums.

Read-only: source files are opened for reading only and never modified.
"""

from __future__ import annotations

import logging
import os
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path

import mutagen

from podbridge.audio_engine.cue import parse_cue, resolve_audio
from podbridge.core.tasks import Cancelled, CancelToken
from podbridge.metadata.cleaner import clean_text
from podbridge.music_library.models import (
    CueSet,
    ScanError,
    ScannedAlbum,
    ScannedPlaylist,
    ScannedTrack,
    ScannedVideo,
    ScanResult,
)

log = logging.getLogger(__name__)

AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".flac", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".ogg", ".oga", ".opus",
     ".wma", ".ape", ".wv", ".mpc", ".m4b", ".dsf"}
)
# ".mp4" is treated as video; audio-only .mp4 files should use .m4a.
VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".m4v", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".mpg", ".mpeg", ".ts", ".flv"}
)
PLAYLIST_EXTENSIONS = frozenset({".m3u", ".m3u8", ".pls"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
ARTWORK_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")
SKIP_DIR_NAMES = frozenset({"$recycle.bin", "system volume information", "@eadir", "lost+found"})
LOSSLESS_CODECS = frozenset({"flac", "alac", "wav", "aiff", "ape", "wavpack", "dsd"})
VARIOUS_ARTISTS = "Various Artists"

_DISC_DIR = re.compile(r"^(cd|disc|disk|dvd)\s*[-_ ]?\d+$", re.IGNORECASE)
_TV_PATTERN = re.compile(r"^(?P<series>.+?)[ ._-]+[Ss](?P<s>\d{1,2})[ ._-]*[Ee](?P<e>\d{1,3})")
_YEAR_IN_NAME = re.compile(r"[\(\[. _-]((?:19|20)\d{2})[\)\]. _-]")
_LEADING_TRACK = re.compile(r"^\s*(?:\d{1,3}\s*[-_. )]+\s*)")

ProgressFn = Callable[[int, Path | None], None]


# --------------------------------------------------------------------------- helpers
def _first(tags: object, key: str) -> str | None:
    try:
        values = tags.get(key)  # type: ignore[attr-defined]
    except Exception:
        return None
    if not values:
        return None
    value = values[0] if isinstance(values, list) else values
    text = str(value).strip()
    return text or None


def parse_int_pair(text: str | None) -> tuple[int | None, int | None]:
    """'3/12' -> (3, 12);  '3' -> (3, None);  garbage -> (None, None)."""
    if not text:
        return None, None
    match = re.match(r"^\s*(\d+)\s*(?:/\s*(\d+))?", text)
    if not match:
        return None, None
    number = int(match.group(1))
    total = int(match.group(2)) if match.group(2) else None
    return (number or None), (total or None)


def parse_year(text: str | None) -> int | None:
    if not text:
        return None
    match = re.search(r"(\d{4})", text)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1900 <= year <= 2100 else None


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _codec_name(audio: mutagen.FileType) -> tuple[str, bool]:
    """(codec, lossless) for a mutagen file object."""
    kind = type(audio).__name__.lower()
    info = audio.info
    if "mp3" in kind or kind == "mp3":
        return "mp3", False
    if "flac" in kind:
        return "flac", True
    if "mp4" in kind:
        codec = str(getattr(info, "codec", "") or "").lower()
        if codec.startswith("alac"):
            return "alac", True
        return "aac", False
    if "wave" in kind or kind == "wave":
        return "wav", True
    if "aiff" in kind:
        return "aiff", True
    if "dsf" in kind or "dsd" in kind:
        return "dsd", True
    if "opus" in kind:
        return "opus", False
    if "vorbis" in kind:
        return "vorbis", False
    if "asf" in kind:
        return "wma", False
    if "monkeys" in kind:
        return "ape", True
    if "wavpack" in kind:
        return "wavpack", True
    if "musepack" in kind:
        return "musepack", False
    if "aac" in kind:
        return "aac", False
    return kind, False


def _has_embedded_art(path: Path) -> bool:
    try:
        raw = mutagen.File(path)
    except Exception:
        return False
    if raw is None:
        return False
    try:
        if getattr(raw, "pictures", None):  # FLAC / Ogg FLAC
            return True
        tags = raw.tags
        if tags is None:
            return False
        keys = list(tags.keys())
        if any(str(k).startswith("APIC") for k in keys):  # ID3
            return True
        if "covr" in keys:  # MP4
            return True
        if "metadata_block_picture" in keys:  # Ogg Vorbis/Opus
            return True
        if "WM/Picture" in keys:  # WMA
            return True
    except Exception:
        return False
    return False


def find_folder_artwork(directory: Path) -> Path | None:
    try:
        files = {p.name.lower(): p for p in directory.iterdir() if p.is_file()}
    except OSError:
        return None
    for stem in ARTWORK_NAMES:
        for ext in (".jpg", ".jpeg", ".png"):
            if (hit := files.get(stem + ext)) is not None:
                return hit
    return None


# Folder names that say where the files were dropped from, not who made them.
_GENERIC_FOLDERS = frozenset({
    "desktop", "downloads", "download", "music", "muzyka", "documents", "dokumenty", "pobrane", "pulpit",
    "users", "usb", "new folder", "nowy folder", "temp", "tmp", "rockbox music", "audio", "mp3", "flac"})


def _is_generic_folder(name: str) -> bool:
    return not name or name.casefold() in _GENERIC_FOLDERS or (len(name) == 2 and name.endswith(":")) or name.endswith(":\\")


def _infer_from_path(track: ScannedTrack) -> None:
    """Fill title/album/artist from file and folder names when tags are missing."""
    path = track.path
    if not track.title:
        stem = _LEADING_TRACK.sub("", path.stem).strip() or path.stem
        if " - " in stem and not track.artist and not track.album_artist:
            artist_part, _, title_part = stem.partition(" - ")
            if artist_part.strip() and title_part.strip():
                track.artist = artist_part.strip()
                track.inferred.add("artist")
                stem = title_part.strip()
        track.title = stem
        track.inferred.add("title")
    if not track.track_no:
        match = re.match(r"^\s*(\d{1,3})\s*[-_. )]", path.stem)
        if match:
            track.track_no = int(match.group(1)) or None
            if track.track_no:
                track.inferred.add("track_no")
    parent = path.parent
    if _DISC_DIR.match(parent.name):
        parent = parent.parent
    if not track.album and parent.name and not _is_generic_folder(parent.name):
        album_name = parent.name
        if not track.artist and not track.album_artist:
            if " - " in album_name:  # "Artist - Album" folder
                artist_part, _, album_part = album_name.partition(" - ")
                if artist_part.strip() and album_part.strip():
                    track.artist, album_name = artist_part.strip(), album_part.strip()
                    track.inferred.add("artist")
            elif parent.parent.name and not _is_generic_folder(parent.parent.name):
                track.artist = parent.parent.name
                track.inferred.add("artist")
        track.album = album_name
        track.inferred.add("album")


def read_track(path: Path) -> ScannedTrack:
    """Read tags + technical info. Raises ValueError if the file is not readable audio."""
    stat = path.stat()
    audio = mutagen.File(path, easy=True)
    if audio is None or audio.info is None:
        raise ValueError("unrecognised or unreadable audio file")
    info = audio.info
    tags = audio.tags
    codec, lossless = _codec_name(audio)
    track_no, track_total = parse_int_pair(_first(tags, "tracknumber") if tags else None)
    disc_no, disc_total = parse_int_pair(_first(tags, "discnumber") if tags else None)
    album_artist = _first(tags, "albumartist") if tags else None
    track = ScannedTrack(
        path=path,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        title=_first(tags, "title") if tags else None,
        artist=_first(tags, "artist") if tags else None,
        album_artist=album_artist,
        album=_first(tags, "album") if tags else None,
        track_no=track_no,
        track_total=track_total,
        disc_no=disc_no,
        disc_total=disc_total,
        year=parse_year(_first(tags, "date") if tags else None),
        genre=_first(tags, "genre") if tags else None,
        duration_s=float(info.length) if getattr(info, "length", None) else None,
        codec=codec,
        container=path.suffix.lower().lstrip("."),
        bitrate=int(info.bitrate) if getattr(info, "bitrate", None) else None,
        sample_rate=int(info.sample_rate) if getattr(info, "sample_rate", None) else None,
        bits_per_sample=int(info.bits_per_sample) if getattr(info, "bits_per_sample", None) else None,
        channels=int(info.channels) if getattr(info, "channels", None) else None,
        lossless=lossless,
        compilation=(_first(tags, "compilation") == "1") if tags else False,
    )
    track.has_artwork = _has_embedded_art(path)
    _infer_from_path(track)
    # Clean junk from the *library/transfer view* of the tags; the source file is never modified.
    track.title = clean_text(track.title)
    track.artist = clean_text(track.artist)
    track.album_artist = clean_text(track.album_artist)
    track.album = clean_text(track.album)
    return track


def classify_video(path: Path, size: int) -> ScannedVideo:
    stem = path.stem
    match = _TV_PATTERN.match(stem)
    if match:
        series = re.sub(r"[._]+", " ", match.group("series")).strip()
        return ScannedVideo(
            path=path, size=size, kind="tv_episode", title=stem,
            series=series, season=int(match.group("s")), episode=int(match.group("e")),
        )
    year_match = _YEAR_IN_NAME.search(stem)
    year = int(year_match.group(1)) if year_match else None
    title = stem[: year_match.start()] if year_match else stem
    title = re.sub(r"[._]+", " ", title).strip() or stem
    return ScannedVideo(path=path, size=size, kind="movie", title=title, year=year)


def read_playlist(path: Path) -> ScannedPlaylist:
    entries: list[Path] = []
    missing = 0
    try:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    except OSError:
        return ScannedPlaylist(path, [], 0)
    lines: Iterable[str] = text.splitlines()
    for line in lines:
        line = line.strip()
        if path.suffix.lower() == ".pls":
            if not line.lower().startswith("file") or "=" not in line:
                continue
            line = line.split("=", 1)[1].strip()
        elif not line or line.startswith("#"):
            continue
        candidate = Path(line.replace("\\", "/")) if os.sep == "/" else Path(line)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        if candidate.exists():
            entries.append(candidate)
        else:
            missing += 1
    return ScannedPlaylist(path, entries, missing)


# --------------------------------------------------------------------------- grouping
def group_albums(tracks: list[ScannedTrack]) -> list[ScannedAlbum]:
    """Group tracks into albums; handles multi-disc folders and compilations."""
    groups: dict[tuple[str, str], list[ScannedTrack]] = defaultdict(list)
    for track in tracks:
        folder = track.path.parent
        if _DISC_DIR.match(folder.name):
            folder = folder.parent
        groups[(str(folder), _norm(track.album))].append(track)

    albums: list[ScannedAlbum] = []
    for (_, _), members in groups.items():
        members.sort(key=lambda t: (t.disc_no or 1, t.track_no or 0, str(t.path)))
        album_name = next((t.album for t in members if t.album), None) or "Unknown Album"
        tagged_aa = [t.album_artist for t in members if t.album_artist]
        artists = {_norm(t.artist) for t in members if t.artist}
        compilation = any(t.compilation for t in members)
        if tagged_aa:
            album_artist = max(set(tagged_aa), key=tagged_aa.count)
            compilation = compilation or _norm(album_artist) == _norm(VARIOUS_ARTISTS)
        elif len(artists) <= 1:
            album_artist = next((t.artist for t in members if t.artist), "Unknown Artist")
        else:
            album_artist, compilation = VARIOUS_ARTISTS, True
        discs = {t.disc_no or 1 for t in members}
        albums.append(
            ScannedAlbum(
                album=album_name,
                album_artist=album_artist,
                compilation=compilation,
                disc_count=max(max(discs), max((t.disc_total or 1) for t in members)),
                tracks=members,
                inferred_from_folder=all("album" in t.inferred for t in members),
            )
        )
    albums.sort(key=lambda a: (_norm(a.album_artist), _norm(a.album)))
    return albums


# --------------------------------------------------------------------------- scanning
def _walk(root: Path, token: CancelToken | None) -> Iterable[Path]:
    stack = [root]
    while stack:
        if token:
            token.raise_if_cancelled()
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = sorted(entries, key=lambda e: e.name.lower())
        except OSError as exc:
            log.warning("Cannot read directory %s: %s", current, exc)
            continue
        subdirs: list[Path] = []
        for entry in children:
            name = entry.name
            if name.startswith(".") or name.lower() in SKIP_DIR_NAMES:
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    subdirs.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=True):
                    yield Path(entry.path)
            except OSError:
                continue
        stack.extend(reversed(subdirs))


def scan_paths(
    paths: Iterable[Path | str],
    *,
    cancel: CancelToken | None = None,
    progress: ProgressFn | None = None,
) -> ScanResult:
    """Scan dropped files/folders. Raises ``Cancelled`` if ``cancel`` is triggered."""
    result = ScanResult()
    seen: set[Path] = set()
    cue_files: list[Path] = []

    def files() -> Iterable[Path]:
        for raw in paths:
            path = Path(raw)
            if path.is_dir():
                yield from _walk(path, cancel)
            elif path.is_file():
                yield path
                if path.suffix.lower() in AUDIO_EXTENSIONS:
                    # A single image file dropped on its own: its CUE sheet lies next to it.
                    try:
                        siblings = sorted(c for c in path.parent.iterdir()
                                          if c.is_file() and c.suffix.lower() == ".cue")
                    except OSError:
                        siblings = []
                    yield from siblings
            else:
                result.errors.append(ScanError(path, "path does not exist"))

    for file in files():
        if cancel:
            cancel.raise_if_cancelled()
        try:
            key = file.resolve()
        except OSError:
            key = file
        if key in seen:
            continue
        seen.add(key)
        result.files_seen += 1
        if progress and result.files_seen % 25 == 0:
            progress(result.files_seen, file)
        ext = file.suffix.lower()
        try:
            if ext in AUDIO_EXTENSIONS:
                track = read_track(file)
                track.folder_artwork = find_folder_artwork(file.parent)
                result.tracks.append(track)
            elif ext in VIDEO_EXTENSIONS:
                result.videos.append(classify_video(file, file.stat().st_size))
            elif ext == ".cue":
                cue_files.append(file)
            elif ext in PLAYLIST_EXTENSIONS:
                result.playlists.append(read_playlist(file))
            else:
                result.other_files += 1
        except Cancelled:
            raise
        except Exception as exc:
            log.warning("Could not read %s: %s", file, exc)
            result.errors.append(ScanError(file, str(exc) or type(exc).__name__))
    if progress:
        progress(result.files_seen, None)
    by_path = {}
    for t in result.tracks:
        try:
            by_path[t.path.resolve()] = t
        except OSError:
            by_path[t.path] = t
    for cue in cue_files:
        try:
            sheet = parse_cue(cue)
            image_path = resolve_audio(sheet) if sheet.is_single_image else None
            image = by_path.get(image_path.resolve()) if image_path else None
        except Exception as exc:
            log.warning("Could not parse %s: %s", cue, exc)
            result.errors.append(ScanError(cue, f"CUE: {exc}"))
            continue
        if image is not None:
            result.cue_sets.append(CueSet(cue, image, sheet))
        else:
            result.other_files += 1
    images = {id(cs.image) for cs in result.cue_sets}
    # Single-image files are handled through their CUE sheet, not as one giant "track" in an album.
    result.albums = group_albums([t for t in result.tracks if id(t) not in images])
    return result
