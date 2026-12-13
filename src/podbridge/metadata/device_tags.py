"""Check and correct the tags of files that are already on the iPod. Qt-free.

The lookup is the same careful MusicBrainz search used for the library; here the result may also *change*
existing tags (shown to the user as old -> new, nothing is written before they confirm).

Writing is safe: the file is copied to a work folder, tagged there, read back to verify, then copied next to the
original under a temporary name and swapped in atomically. The previous tag values are saved to a JSON file so the
change can be reverted.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

import mutagen

from podbridge.core.tasks import CancelToken
from podbridge.device_manager.library import DeviceTrack
from podbridge.device_manager.models import DeviceInfo
from podbridge.audio_engine.cue import CueSheet, parse_cue
from podbridge.metadata.enrich import Suggestion, TrackQuery
from podbridge.metadata.musicbrainz import Candidate
from podbridge.music_library.scanner import AUDIO_EXTENSIONS
from podbridge.tagging.writer import can_write, write_tags

log = logging.getLogger(__name__)
_KEY = {"title": "title", "artist": "artist", "album": "album", "album_artist": "albumartist", "year": "date"}


def _first(tags, *keys) -> str | None:
    for k in keys:
        v = tags.get(k) if tags is not None else None
        if v:
            return str(v[0]) if isinstance(v, list) else str(v)
    return None


def _year(text: str | None) -> int | None:
    try:
        return int((text or "")[:4])
    except ValueError:
        return None


def build_queries(device: DeviceInfo, tracks: list[DeviceTrack], cancel: CancelToken | None = None) -> list[TrackQuery]:
    """One query per file, with title/artist/album/album artist/year read from the file's own tags."""
    out = []
    for t in tracks:
        if cancel:
            cancel.raise_if_cancelled()
        path = device.mount_point / t.rel
        album_artist = year = None
        try:
            easy = mutagen.File(path, easy=True)
            if easy is not None and easy.tags is not None:
                album_artist = _first(easy.tags, "albumartist")
                year = _year(_first(easy.tags, "date", "year"))
        except Exception:  # noqa: BLE001 - unreadable tags: the lookup just has less to go on
            pass
        out.append(TrackQuery(path, t.rel, t.title, t.artist, t.album, album_artist, year, t.duration_s,
                              frozenset(), True))
    return out


def _track_number(path: Path) -> int | None:
    try:
        easy = mutagen.File(path, easy=True)
        text = _first(easy.tags, "tracknumber") if easy is not None else None
    except Exception:  # noqa: BLE001
        text = None
    for source in (text or "", path.stem):
        digits = ""
        for ch in source:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits:
            return int(digits)
    return None


def _cue_for(folder: Path, cache: dict[Path, tuple[CueSheet | None, int]]) -> tuple[CueSheet | None, int]:
    """The CUE sheet describing the audio in this folder (or in the album folder above a CD subfolder)."""
    if folder in cache:
        return cache[folder]
    result: tuple[CueSheet | None, int] = (None, 0)
    for candidate in (folder, folder.parent):
        try:
            names = sorted(candidate.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        audio = sum(1 for p in names if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS)
        sheets = []
        for p in names:
            if p.is_file() and p.suffix.lower() == ".cue":
                try:
                    sheet = parse_cue(p)
                except (OSError, ValueError):
                    continue
                if sheet.tracks:
                    sheets.append(sheet)
        if sheets:
            best = next((c for c in sheets if len(c.tracks) == audio), sheets[0])
            result = (best, audio)
            break
        if candidate == folder.parent:
            break
    cache[folder] = result
    return result


def add_cue_suggestions(device: DeviceInfo, queries: list[TrackQuery],
                        suggestions: list[Suggestion]) -> list[Suggestion]:
    """Fill tags that are still missing from a CUE sheet lying next to the files (works offline).

    Album-level values (album, album artist, year) come from the sheet header; title and artist come from the
    sheet's TRACK entries when the folder holds one file per track (a single-image album has only the header).
    Existing tags are never changed from a CUE; MusicBrainz suggestions only get the gaps filled.
    """
    by_path = {s.query.path: s for s in suggestions}
    out = list(suggestions)
    cache: dict[Path, tuple[CueSheet | None, int]] = {}
    for q in queries:
        sheet, audio = _cue_for(q.path.parent, cache)
        if sheet is None:
            continue
        missing = set(q.missing())
        # the scanner fills a missing title/album from the file and folder name: those count as missing too
        stem = q.path.stem.casefold()
        bare = stem.lstrip("0123456789 .-_)").strip()
        if (q.title or "").casefold() in (stem, bare):
            missing.add("title")
        if (q.album or "").casefold() == q.path.parent.name.casefold():
            missing.add("album")
        values: dict[str, object] = {}
        if "album" in missing and sheet.title:
            values["album"] = sheet.title
        if "album_artist" in missing and sheet.performer:
            values["album_artist"] = sheet.performer
        year = _year(sheet.date)
        if "year" in missing and year:
            values["year"] = year
        number = _track_number(q.path)
        if number and audio > 1 and 1 <= number <= len(sheet.tracks):
            entry = sheet.tracks[number - 1]
            if "title" in missing and entry.title:
                values["title"] = entry.title
            if "artist" in missing and (entry.performer or sheet.performer):
                values["artist"] = entry.performer or sheet.performer
        existing = by_path.get(q.path)
        if existing is not None:
            values = {k: v for k, v in values.items() if k not in existing.proposed}
            existing.proposed.update(values)
        elif values:
            cand = Candidate(str(values.get("title") or q.title or ""), str(values.get("artist") or q.artist or ""),
                             str(values.get("album") or q.album or "") or None, sheet.performer,
                             year, number, 100, None, None, "cue")
            out.append(Suggestion(q, cand, values, True, {}))
    return out


def _patch(s: Suggestion) -> dict[str, str]:
    return {_KEY[k]: str(v) for k, v in s.proposed.items() if k in _KEY}


def apply_corrections(device: DeviceInfo, suggestions: list[Suggestion], backup_dir: Path,
                      cancel: CancelToken | None = None,
                      progress=None) -> tuple[int, list[str], Path | None]:
    """Write the accepted corrections into the files on the iPod. Returns (written, errors, backup file)."""
    chosen = [s for s in suggestions if s.accepted and s.proposed]
    root = device.mount_point.resolve()
    work = Path(tempfile.mkdtemp(prefix="podbridge-tags-"))
    done, errors, log_rows = 0, [], []
    try:
        for n, s in enumerate(chosen, 1):
            if cancel:
                cancel.raise_if_cancelled()
            if progress:
                progress(n, len(chosen))
            path = s.query.path
            try:
                real = path.resolve()
                real.relative_to(root)
                if not can_write(real):
                    raise ValueError(f"cannot write tags into {real.suffix} files")
                patch = _patch(s)
                tmp = work / f"t{n}{real.suffix}"
                shutil.copyfile(real, tmp)
                write_tags(tmp, patch)
                check = mutagen.File(tmp, easy=True)  # must still open and carry the new values
                if check is None or not check.tags or (_first(check.tags, "title") is None and "title" not in patch):
                    raise ValueError("verification of the tagged copy failed")
                part = real.with_name(f".podbridge-{os.getpid()}-{real.name}.part")
                try:
                    shutil.copyfile(tmp, part)
                    with part.open("r+b") as fh:
                        os.fsync(fh.fileno())
                    if part.stat().st_size != tmp.stat().st_size:
                        raise OSError("size mismatch after copying")
                    os.replace(part, real)
                finally:
                    part.unlink(missing_ok=True)
                tmp.unlink(missing_ok=True)
                done += 1
                log_rows.append({"rel": real.relative_to(root).as_posix(),
                                 "previous": {_KEY[k]: str(v) for k, v in s.previous.items() if k in _KEY},
                                 "new": patch})
            except (OSError, ValueError, mutagen.MutagenError) as exc:
                errors.append(f"{path.name}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    backup = None
    if log_rows:
        folder = backup_dir / "tag-edits"
        folder.mkdir(parents=True, exist_ok=True)
        backup = folder / f"{device.uid.replace(':', '_')}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        backup.write_text(json.dumps({"device": device.uid, "edits": log_rows}, ensure_ascii=False, indent=1),
                          encoding="utf-8")
    return done, errors, backup


def revert(device: DeviceInfo, backup_file: Path) -> tuple[int, list[str]]:
    """Put the previous tag values back (only the fields that had a previous value)."""
    data = json.loads(backup_file.read_text(encoding="utf-8"))
    n, errors = 0, []
    for e in data.get("edits", []):
        path = device.mount_point / e["rel"]
        if not e.get("previous"):
            continue
        try:
            write_tags(path, e["previous"])
            n += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{e['rel']}: {exc}")
    return n, errors


def refresh_tracks(device: DeviceInfo, rels: list[str]) -> list[DeviceTrack]:
    """Fresh DeviceTrack objects (tags re-read from the files) for the given iPod-relative paths."""
    out = []
    for rel in rels:
        path = device.mount_point / rel
        try:
            easy = mutagen.File(path, easy=True)
            tags = easy.tags if easy is not None else None
            duration = float(easy.info.length) if easy is not None and easy.info is not None else None
            size = path.stat().st_size
        except Exception:  # noqa: BLE001
            continue
        out.append(DeviceTrack(rel, _first(tags, "title"), _first(tags, "artist"), _first(tags, "album"),
                               _num(_first(tags, "tracknumber")), duration, path.suffix.lstrip(".").lower(), size))
    return out


def _num(text: str | None) -> int | None:
    try:
        return int((text or "").split("/")[0])
    except ValueError:
        return None
