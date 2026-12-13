from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from podbridge.audio_engine.cue import CueSheet


@dataclass
class ScannedTrack:
    path: Path
    size: int
    mtime_ns: int
    title: str | None = None
    artist: str | None = None
    album_artist: str | None = None
    album: str | None = None
    track_no: int | None = None
    track_total: int | None = None
    disc_no: int | None = None
    disc_total: int | None = None
    year: int | None = None
    genre: str | None = None
    duration_s: float | None = None
    codec: str | None = None
    container: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bits_per_sample: int | None = None
    channels: int | None = None
    lossless: bool = False
    has_artwork: bool = False
    compilation: bool = False
    folder_artwork: Path | None = None
    # Fields filled from the folder/file name rather than from tags.
    inferred: set[str] = field(default_factory=set)


@dataclass
class ScannedAlbum:
    album: str
    album_artist: str
    compilation: bool
    disc_count: int
    tracks: list[ScannedTrack]
    inferred_from_folder: bool = False


@dataclass
class ScannedVideo:
    path: Path
    size: int
    kind: str  # "movie" | "tv_episode"
    title: str
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    year: int | None = None


@dataclass
class ScannedPlaylist:
    path: Path
    entries: list[Path]
    missing: int


@dataclass
class CueSet:
    """A single-image album: one audio file + a .cue sheet listing its tracks."""

    cue_path: Path
    image: ScannedTrack
    sheet: CueSheet


@dataclass
class ScanError:
    path: Path
    reason: str


@dataclass
class ScanResult:
    tracks: list[ScannedTrack] = field(default_factory=list)
    albums: list[ScannedAlbum] = field(default_factory=list)
    videos: list[ScannedVideo] = field(default_factory=list)
    playlists: list[ScannedPlaylist] = field(default_factory=list)
    other_files: int = 0
    cue_sets: list[CueSet] = field(default_factory=list)
    errors: list[ScanError] = field(default_factory=list)
    files_seen: int = 0
