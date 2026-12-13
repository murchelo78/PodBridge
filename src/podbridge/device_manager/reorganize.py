"""Move files on the iPod into ``<MusicRoot>/<Artist>/<Album>/NN - Title.ext`` according to their tags. Qt-free.

Safety: nothing is ever overwritten (a move whose target exists is skipped), moves stay inside the music folders
of the iPod, playlists are rewritten with a backup copy first, and every run writes an undo log. Cover and other
non-audio files travel with the album. Rockbox's database must be refreshed afterwards (Update database).
"""

from __future__ import annotations

import json
import logging
import os
import posixpath
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import mutagen

from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.cleanup import _prune
from podbridge.device_manager.library import music_roots
from podbridge.device_manager.models import DeviceInfo
from podbridge.music_library.scanner import AUDIO_EXTENSIONS
from podbridge.playlists.device_playlists import rewrite_playlists
from podbridge.transfer_queue.paths import sanitize_component, track_filename

log = logging.getLogger(__name__)


@dataclass
class Plan:
    moves: list[tuple[str, str]] = field(default_factory=list)  # (from rel, to rel), audio and companion files
    skipped: list[str] = field(default_factory=list)  # human-readable reasons

    @property
    def audio_moves(self) -> int:
        return sum(1 for a, _ in self.moves if Path(a).suffix.lower() in AUDIO_EXTENSIONS)


def _first(tags, key: str) -> str | None:
    v = tags.get(key) if tags is not None else None
    if v:
        return str(v[0]) if isinstance(v, list) else str(v)
    return None


def _num(text: str | None) -> int | None:
    digits = ""
    for ch in text or "":
        if ch.isdigit():
            digits += ch
        else:
            break
    return int(digits) if digits else None


def _root_of(device: DeviceInfo, rel: str) -> str | None:
    top = rel.split("/", 1)[0]
    return top if any(r.name == top for r in music_roots(device)) else None


def plan_moves(device: DeviceInfo, rels: list[str]) -> Plan:
    """Where each file would go. ``rels``: audio files (iPod-relative) whose album folders should be tidied."""
    plan = Plan()
    mount = device.mount_point
    info: dict[str, tuple[str, str, int | None, int | None, str]] = {}
    for rel in rels:
        top = _root_of(device, rel)
        if top is None:
            plan.skipped.append(f"{rel}: outside the music folders")
            continue
        try:
            easy = mutagen.File(mount / rel, easy=True)
            tags = easy.tags if easy is not None else None
        except Exception:  # noqa: BLE001
            tags = None
        artist = _first(tags, "albumartist") or _first(tags, "artist")
        album = _first(tags, "album")
        if not artist or not album:
            plan.skipped.append(f"{rel}: artist or album tag missing")
            continue
        info[rel] = (top, f"{sanitize_component(artist, 'Unknown Artist')}/{sanitize_component(album, 'Unknown Album')}",
                     _num(_first(tags, "tracknumber")), _num(_first(tags, "discnumber")), _first(tags, "title") or "")
    discs: dict[tuple[str, str], set[int]] = {}
    for top, folder, _t, disc, _title in info.values():
        if disc:
            discs.setdefault((top, folder), set()).add(disc)
    taken: set[str] = set()
    src_set = set(rels)
    moved_folders: dict[str, set[str]] = {}  # source folder -> target folders of its audio files
    for rel, (top, folder, track, disc, title) in info.items():
        name = track_filename(track, disc, len(discs.get((top, folder), ())), title or Path(rel).stem, Path(rel).suffix)
        dst = f"{top}/{folder}/{name}"
        src_folder = posixpath.dirname(rel)
        if dst.casefold() == rel.casefold():
            moved_folders.setdefault(src_folder, set()).add(posixpath.dirname(dst))
            continue
        if dst.casefold() in taken or ((mount / dst).exists() and dst not in src_set):
            plan.skipped.append(f"{rel}: target already exists ({dst})")
            continue
        taken.add(dst.casefold())
        plan.moves.append((rel, dst))
        moved_folders.setdefault(src_folder, set()).add(posixpath.dirname(dst))
    # companion files (cover, cue, logs) follow the album when all of its audio goes to one folder
    handled = {a for a, _ in plan.moves}
    for src_folder, targets in moved_folders.items():
        if len(targets) != 1:
            continue
        dst_folder = next(iter(targets))
        if dst_folder.casefold() == src_folder.casefold():
            continue
        folder_path = mount / src_folder
        try:
            siblings = sorted(os.scandir(folder_path), key=lambda e: e.name.lower())
        except OSError:
            continue
        audio_here = [e.name for e in siblings if e.is_file() and Path(e.name).suffix.lower() in AUDIO_EXTENSIONS]
        if any(f"{src_folder}/{n}" not in handled for n in audio_here):
            continue  # some audio stays behind: leave the extras with it
        for e in siblings:
            if not e.is_file(follow_symlinks=False) or e.name.startswith(".") or Path(e.name).suffix.lower() in AUDIO_EXTENSIONS:
                continue
            dst = f"{dst_folder}/{e.name}"
            if (mount / dst).exists() or dst.casefold() in taken:
                plan.skipped.append(f"{src_folder}/{e.name}: target already exists")
                continue
            taken.add(dst.casefold())
            plan.moves.append((f"{src_folder}/{e.name}", dst))
    return plan


def _do_moves(device: DeviceInfo, moves: list[tuple[str, str]], cancel: CancelToken | None,
              progress=None) -> tuple[list[tuple[str, str]], list[str]]:
    root = device.mount_point.resolve()
    allowed = [r.resolve() for r in music_roots(device)]
    done, errors = [], []
    for n, (src, dst) in enumerate(moves, 1):
        if cancel:
            cancel.raise_if_cancelled()
        if progress:
            progress(n, len(moves))
        try:
            s, d = root / src, root / dst
            if s.is_symlink() or not s.is_file():
                raise ValueError("source missing")
            if not any(s.resolve().is_relative_to(a) and d.resolve().is_relative_to(a) for a in allowed):
                raise ValueError("outside the music folders")
            if d.exists():
                raise FileExistsError("target exists")
            d.parent.mkdir(parents=True, exist_ok=True)
            os.rename(s, d)  # same volume: atomic, and fails instead of overwriting on Windows
            done.append((src, dst))
        except (OSError, ValueError) as exc:
            errors.append(f"{src}: {exc}")
    for folder in sorted({(root / a).parent for a, _ in done}, key=lambda p: len(p.parts), reverse=True):
        _prune(folder, root, allowed)
    return done, errors


def _update_db(device: DeviceInfo, moves: list[tuple[str, str]], db: Database | None) -> None:
    if db is None:
        return
    with db.transaction() as conn:
        for a, b in moves:
            conn.execute("UPDATE transfers SET dest_rel=? WHERE device_uid=? AND dest_rel=?", (b, device.uid, a))


def execute(device: DeviceInfo, plan: Plan, db: Database | None, backup_dir: Path,
            cancel: CancelToken | None = None, progress=None) -> tuple[int, int, list[str], Path | None]:
    """Run the plan. Returns (files moved, playlists changed, errors, undo log)."""
    done, errors = _do_moves(device, plan.moves, cancel, progress)
    if not done:
        return 0, 0, errors, None
    mapping = dict(done)
    _update_db(device, done, db)
    changed = rewrite_playlists(device, mapping, backup_dir / "playlists-before-move")
    folder = backup_dir / "reorganize"
    folder.mkdir(parents=True, exist_ok=True)
    log_file = folder / f"{device.uid.replace(':', '_')}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    log_file.write_text(json.dumps({"device": device.uid, "moves": done}, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(done), changed, errors, log_file


def undo(device: DeviceInfo, log_file: Path, db: Database | None, backup_dir: Path) -> tuple[int, list[str]]:
    data = json.loads(log_file.read_text(encoding="utf-8"))
    back = [(b, a) for a, b in data.get("moves", [])]
    done, errors = _do_moves(device, back, None)
    if done:
        _update_db(device, done, db)
        rewrite_playlists(device, dict(done), backup_dir / "playlists-before-move")
    return len(done), errors
