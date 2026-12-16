"""Qt bridge between the Qt-free services and the widgets.

All service callbacks arrive on worker threads; they are re-emitted as Qt signals, which Qt
delivers on the GUI thread (queued connections), so widgets never get touched off-thread.
"""

from __future__ import annotations

import dataclasses
import logging
import shutil
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from podbridge.app import AppContext
from podbridge.backup.device_backup import backup_device_metadata
from podbridge.core import paths as app_paths
from podbridge.core.tasks import TaskContext, TaskInfo, TaskState
from podbridge.device_manager.manager import DeviceChanges
from podbridge.device_manager.models import DeviceInfo
from podbridge.localization.i18n import tr
from podbridge.device_manager.destinations import IMPLEMENTED, Destination, resolve_destination
from podbridge.music_library.scanner import scan_paths
from podbridge.artwork.covers import find_cover_bytes
from podbridge.audio_engine import ffmpeg, ffmpeg_install
from podbridge.audio_engine.cue import split_cue, utf8_cue_bytes
from podbridge.device_manager.eject import eject_device
from podbridge.music_library.models import ScannedAlbum
from podbridge.transfer_queue import apple as apple_transfer
from podbridge.transfer_queue.paths import sanitize_component
from podbridge.metadata import acoustid, fpcalc_install
from podbridge.statistics.playback import Play, read_device_plays
from podbridge.apple_firmware.itunesdb import AppleDB, ITunesDBError, itunesdb_path, read_itunesdb
from podbridge.device_manager.cleanup import delete_files
from podbridge.photo_engine import apple_photos as app_photos
from podbridge.photo_engine import rockbox_photos as rp
from podbridge.video_engine import apple_video
from podbridge.video_engine import rockbox_video as rv
from podbridge.artwork import smart
from podbridge.metadata import device_tags
from podbridge.device_manager.library import DeviceTrack, scan_device_library
from podbridge.metadata import enrich as enrichment
from podbridge.metadata.musicbrainz import LookupError_, MusicBrainz
from podbridge.metadata.overrides import apply_overrides, save_override
from podbridge.transfer_queue.prepare import compute_replaygain
from podbridge.transfer_queue.rockbox import NotEnoughSpace, build_plan, execute_plan
from podbridge.ui.formatting import format_bytes

log = logging.getLogger(__name__)

POLL_INTERVAL_MS = 3000


class Controller(QObject):
    devices_changed = Signal()
    active_device_changed = Signal(object)  # DeviceInfo | None
    task_updated = Signal(object)  # TaskInfo
    library_changed = Signal()
    message = Signal(str)  # user-visible status line
    music_root_needed = Signal(object)
    ffmpeg_changed = Signal()
    playlists_changed = Signal()
    plays_ready = Signal(str)  # device uid whose playback log was just read
    apple_db_ready = Signal(str)  # device uid whose iTunesDB was just read (or failed)
    device_library_ready = Signal(str)  # device uid whose scan just finished
    device_library_scanning = Signal(bool)
    artwork_ready = Signal(object)  # list[AlbumNeed] after a scan or a search
    artwork_saved = Signal(int)
    _job_finished = Signal(object)
    device_tags_ready = Signal(object, object)  # (suggestions, notes) from 'check and fix tags'
    videos_changed = Signal()  # the list of videos on the iPod may have changed
    photos_changed = Signal()  # the list of photos on the iPod may have changed
    enrich_ready = Signal(object, object)  # (list[Suggestion], list[str] notes)
    cue_choice_needed = Signal(int)  # number of CUE albums found  # DeviceInfo
    destination_choice_needed = Signal(object, object)  # (DeviceInfo, tuple[Destination, ...])

    _polled = Signal(object)  # DeviceChanges, emitted from the poll thread
    _ejected = Signal(object, str)  # EjectResult, device name

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._active_uid: str | None = None
        self._scan_task_ids: set[int] = set()
        self._scan_force_ask: set[int] = set()  # scans whose transfer must ask for the destination again
        self._transfer_task_ids: set[int] = set()
        self._ffmpeg_task_id: int | None = None
        self._fpcalc_task_id: int | None = None
        self._enrich_task_id: int | None = None
        self._device_tracks: dict[str, list[DeviceTrack]] = {}
        self._scan_task: tuple[int, str] | None = None
        self._delete_task_id: int | None = None
        self._video_task_ids: set[int] = set()
        self._jobs: dict[int, object] = {}  # task id -> callback(info), run on the GUI thread when the task ends
        self._dtag_task: tuple[int, str] | None = None  # (task id, check|apply)
        self._art_task: tuple[int, str] | None = None  # (task id, kind: scan|find|save)
        self._video_list_task: tuple[int, str] | None = None
        self._video_delete_task_id: int | None = None
        self._device_videos: dict[str, list] = {}
        self._photo_task_ids: set[int] = set()
        self._photo_list_task: tuple[int, str] | None = None
        self._photo_delete_task_id: int | None = None
        self._photo_problem_cache: dict = {}
        self._photo_rescan = False  # a change finished while a listing was still running: list again afterwards
        self._device_photos: dict[str, list] = {}
        self._apple_db: dict[str, AppleDB | str] = {}  # uid -> parsed db, or an error text
        self._apple_task: tuple[int, str] | None = None
        self._plays: dict[str, list[Play]] = {}
        self._plays_task: tuple[int, str] | None = None
        self._save_task_id: int | None = None
        self._pending: tuple[DeviceInfo, object, bool, Destination] | None = None  # awaiting music root
        self._pending_cue: tuple[DeviceInfo, object, Destination] | None = None  # awaiting split/copy choice
        self._pending_destination: tuple[DeviceInfo, object, tuple] | None = None  # awaiting Rockbox/Apple choice
        self._poll_lock = threading.Lock()
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll_devices)
        self._polled.connect(self._on_polled)
        self._ejected.connect(self._on_ejected)
        ctx.tasks.subscribe(self._on_task)
        self._job_finished.connect(self._call_job_done)

    # ------------------------------------------------------------------ devices
    def start(self) -> None:
        self.poll_devices()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def poll_devices(self) -> None:
        if not self._poll_lock.acquire(blocking=False):
            return  # previous poll still running

        def work() -> None:
            try:
                self._polled.emit(self.ctx.devices.refresh())
            except Exception:
                log.exception("device poll failed")
            finally:
                self._poll_lock.release()

        threading.Thread(target=work, name="device-poll", daemon=True).start()

    def _on_polled(self, changes: DeviceChanges) -> None:
        if not changes:
            return
        for device in changes.connected:
            self._backup_async(device)
        # Auto-switch to the most recently connected device; fall back if active one vanished.
        if changes.connected:
            self._active_uid = changes.connected[-1].uid
        elif self._active_uid and self.ctx.devices.get(self._active_uid) is None:
            devices = self.ctx.devices.devices()
            self._active_uid = devices[-1].uid if devices else None
        self.devices_changed.emit()
        self.active_device_changed.emit(self.active_device())

    def _backup_async(self, device: DeviceInfo) -> None:
        def work() -> None:
            try:
                backup_device_metadata(device, app_paths.backup_dir())
            except Exception:
                log.exception("metadata backup failed for %s", device.name)

        threading.Thread(target=work, name="device-backup", daemon=True).start()

    def set_model_override(self, uid: str, model_key: str | None) -> None:
        self.ctx.device_config.update(uid, model_override=model_key)
        self.poll_devices()

    def devices(self) -> list[DeviceInfo]:
        return self.ctx.devices.devices()

    def active_device(self) -> DeviceInfo | None:
        if self._active_uid is None:
            return None
        return self.ctx.devices.get(self._active_uid)

    def set_active_device(self, uid: str | None) -> None:
        if uid != self._active_uid:
            self._active_uid = uid
            self.active_device_changed.emit(self.active_device())

    # ------------------------------------------------------------------ tasks
    def _on_task(self, info: TaskInfo) -> None:
        self.task_updated.emit(info)
        if info.id in self._jobs and info.state.finished:
            self._job_finished.emit(info)  # queued to the GUI thread: _on_task itself may run on a worker thread
        elif info.id in self._scan_task_ids and info.state.finished:
            self._scan_task_ids.discard(info.id)
            self._finish_scan(info)
        elif self._scan_task and info.id == self._scan_task[0] and info.state.finished:
            uid = self._scan_task[1]
            self._scan_task = None
            if info.state is TaskState.SUCCEEDED:
                self._device_tracks[uid] = info.result
            elif info.state is TaskState.FAILED:
                self.message.emit(tr("device_library.failed", error=info.error or "?"))
            self.device_library_scanning.emit(False)
            self.device_library_ready.emit(uid)
        elif info.id == self._delete_task_id and info.state.finished:
            self._delete_task_id = None
            if info.state is TaskState.SUCCEEDED:
                deleted, errors = info.result
                self.message.emit(tr("cleanup.done", count=deleted)
                                  + (" " + tr("cleanup.errors", count=len(errors)) if errors else ""))
            else:
                self.message.emit(tr("cleanup.failed", error=info.error or "?"))
            self.scan_device_library()
            self.playlists_changed.emit()
        elif self._plays_task and info.id == self._plays_task[0] and info.state.finished:
            uid = self._plays_task[1]
            self._plays_task = None
            self._plays[uid] = info.result if info.state is TaskState.SUCCEEDED else []
            self.plays_ready.emit(uid)
        elif (self._apple_task and info.state.finished
              and (info.id == self._apple_task[0]
                   or (self._apple_task[0] < 0 and info.name == tr("apple_db.task_name")))):
            uid = self._apple_task[1]
            self._apple_task = None
            self._apple_db[uid] = info.result if info.state is TaskState.SUCCEEDED else (info.error or "?")
            self.apple_db_ready.emit(uid)
        elif info.id == self._enrich_task_id and info.state.finished:
            self._enrich_task_id = None
            if info.state is TaskState.SUCCEEDED:
                self.enrich_ready.emit(*info.result)
            elif info.state is TaskState.FAILED:
                self.message.emit(tr("enrich.failed", error=info.error or "?"))
            else:
                self.message.emit(tr("enrich.cancelled"))
        elif info.id == self._save_task_id and info.state.finished:
            self._save_task_id = None
            self.message.emit(tr("enrich.saved", count=info.result or 0) if info.state is TaskState.SUCCEEDED
                              else tr("enrich.failed", error=info.error or "?"))
            self.library_changed.emit()
        elif info.id == self._ffmpeg_task_id and info.state.finished:
            self._ffmpeg_task_id = None
            if info.state.name == "SUCCEEDED":
                self.message.emit(tr("ffmpeg.installed"))
            elif info.state.name == "FAILED":
                self.message.emit(tr("ffmpeg.install_failed", error=info.error or "?"))
            self.ffmpeg_changed.emit()
        elif info.id == self._fpcalc_task_id and info.state.finished:
            self._fpcalc_task_id = None
            if info.state.name == "SUCCEEDED":
                self.message.emit(tr("fpcalc.installed"))
            elif info.state.name == "FAILED":
                self.message.emit(tr("fpcalc.install_failed", error=info.error or "?"))
            self.ffmpeg_changed.emit()
        elif self._dtag_task and info.id == self._dtag_task[0] and info.state.finished:
            kind = self._dtag_task[1]
            self._dtag_task = None
            if info.state is TaskState.SUCCEEDED and kind == "check":
                self.device_tags_ready.emit(*info.result)
            elif info.state is TaskState.SUCCEEDED:
                written, errors, backup, extra = info.result
                text = tr("tags.applied", count=written)
                if extra["moved"]:
                    text += " " + tr("tags.moved", count=extra["moved"], playlists=extra["playlists"])
                if extra["skipped"]:
                    text += " " + tr("tags.moved_skipped", count=len(extra["skipped"]), reason=extra["skipped"][0])
                if extra["covers"]:
                    text += " " + tr("tags.covers_saved", count=extra["covers"])
                if extra["undo"]:
                    text += " " + tr("tags.undo_log", name=extra["undo"].name)
                if errors:
                    text += " " + tr("tags.apply_errors", count=len(errors), error=errors[0])
                if backup:
                    text += " " + tr("tags.backup", name=backup.name)
                self.message.emit(text)
                self.scan_device_library()
            elif info.state is TaskState.FAILED:
                self.message.emit(tr("tags.failed", error=info.error or "?"))
                if kind == "check":
                    self.device_tags_ready.emit([], [])
            elif kind == "check":
                self.device_tags_ready.emit([], [])
        elif self._art_task and info.id == self._art_task[0] and info.state.finished:
            kind = self._art_task[1]
            self._art_task = None
            if info.state is TaskState.SUCCEEDED:
                if kind == "save":
                    saved, errors = info.result
                    self.message.emit(tr("artwork.saved", count=saved)
                                      + (" " + tr("artwork.save_errors", count=len(errors)) if errors else ""))
                    self.artwork_saved.emit(saved)
                else:
                    self.artwork_ready.emit(info.result)
            elif info.state is TaskState.FAILED:
                self.message.emit(tr("artwork.failed", error=info.error or "?"))
                self.artwork_ready.emit(None)
            else:
                self.artwork_ready.emit(None)
        elif info.id in self._video_task_ids and info.state.finished:
            self._video_task_ids.discard(info.id)
            self._finish_video_send(info)
        elif self._video_list_task and info.id == self._video_list_task[0] and info.state.finished:
            uid = self._video_list_task[1]
            self._video_list_task = None
            self._device_videos[uid] = info.result if info.state is TaskState.SUCCEEDED else []
            self.videos_changed.emit()
        elif info.id == self._video_delete_task_id and info.state.finished:
            self._video_delete_task_id = None
            if info.state is TaskState.SUCCEEDED:
                deleted, errors = info.result
                self.message.emit(tr("cleanup.done", count=deleted)
                                  + (" " + tr("cleanup.errors", count=len(errors)) if errors else ""))
            else:
                self.message.emit(tr("cleanup.failed", error=info.error or "?"))
            self.scan_device_videos()
        elif info.id in self._photo_task_ids and info.state.finished:
            self._photo_task_ids.discard(info.id)
            self._finish_photo_send(info)
        elif (self._photo_list_task and info.state.finished
              and (info.id == self._photo_list_task[0]
                   or (self._photo_list_task[0] < 0 and info.name == tr("photos.task_list")))):
            uid = self._photo_list_task[1]
            self._photo_list_task = None
            self._device_photos[uid] = info.result if info.state is TaskState.SUCCEEDED else []
            self.photos_changed.emit()
            if self._photo_rescan:
                self._photo_rescan = False
                self.scan_device_photos()
        elif info.id == self._photo_delete_task_id and info.state.finished:
            self._photo_delete_task_id = None
            if info.state is TaskState.SUCCEEDED:
                deleted, errors = info.result
                self.message.emit(tr("cleanup.done", count=deleted)
                                  + (" " + tr("cleanup.errors", count=len(errors)) if errors else ""))
            else:
                self.message.emit(tr("cleanup.failed", error=info.error or "?"))
            self.scan_device_photos()
        elif info.id in self._transfer_task_ids and info.state.finished:
            self._transfer_task_ids.discard(info.id)
            self._finish_transfer(info)

    def _call_job_done(self, info: TaskInfo) -> None:
        done = self._jobs.pop(info.id, None)
        if done is not None:
            done(info)

    def run_job(self, title: str, work, done) -> int:
        """Run ``work(task_context)`` in the background; ``done(task_info)`` is called on the GUI thread afterwards."""
        task_id = self.ctx.tasks.submit(title, work).info.id
        self._jobs[task_id] = done
        return task_id

    def cancel_task(self, task_id: int) -> None:
        self.ctx.tasks.cancel(task_id)

    # ------------------------------------------------------------------ album sources (folder / NAS / plugins)
    def source_providers(self) -> tuple[list, list[str]]:
        from podbridge.plugins_api import build_providers

        return build_providers(self.ctx.settings)

    def search_sources(self, providers: list, query: str, done) -> int:
        from podbridge.plugins_api import search_all

        def work(task: TaskContext):
            task.report(None, query)
            return search_all(providers, query, task.token)

        return self.run_job(tr("src.task_search"), work, done)

    def send_source_album(self, hit) -> bool:
        """Fetch the chosen album as a local folder, then import it exactly like a dropped folder, which
        also queues it for the connected iPod (tags, cover, ReplayGain). Returns False when there is no iPod."""
        from podbridge.plugins_api import fetch

        if self.active_device() is None:
            self.message.emit(tr("src.no_device"))
            return False

        def work(task: TaskContext):
            return fetch(hit, task.token, lambda f, text: task.report(f, text))

        def done(info: TaskInfo) -> None:
            if info.state is TaskState.SUCCEEDED:
                self.import_paths([info.result], ask_destination=True)
            elif info.state is TaskState.FAILED:
                self.message.emit(tr("src.fetch_failed", error=info.error or "?"))
            else:
                self.message.emit(tr("scan.cancelled"))

        self.run_job(tr("src.task_fetch", name=hit.album.title), work, done)
        return True

    # ------------------------------------------------------------------ importing
    def import_paths(self, paths: list[Path], ask_destination: bool = False) -> None:
        """Scan dropped files/folders in the background and add them to the library. With ``ask_destination`` the
        question "Rockbox / Apple firmware / both" is asked even if an answer was remembered for this iPod."""

        def work(task: TaskContext) -> dict[str, int]:
            def progress(count: int, _current: Path | None) -> None:
                task.report(None, tr("scan.progress", count=count))

            result = scan_paths(paths, cancel=task.token, progress=progress)
            task.report(None, tr("scan.progress", count=result.files_seen))
            stats = self.ctx.library.import_tracks(result.tracks)
            return {
                "tracks": len(result.tracks), "albums": len(result.albums),
                "videos": len(result.videos), "playlists": len(result.playlists),
                "errors": len(result.errors), "added": stats.added,
                "scan": result,
            }

        handle = self.ctx.tasks.submit(tr("scan.task_name"), work)
        self._scan_task_ids.add(handle.info.id)
        if ask_destination:
            self._scan_force_ask.add(handle.info.id)

    def _finish_scan(self, info: TaskInfo) -> None:
        force_ask = info.id in self._scan_force_ask
        self._scan_force_ask.discard(info.id)
        if info.state is TaskState.CANCELLED:
            self.message.emit(tr("scan.cancelled"))
            return
        if info.state is TaskState.FAILED:
            self.message.emit(tr("scan.failed", error=info.error or ""))
            return
        r = info.result
        text = tr("scan.summary", tracks=r["tracks"], albums=r["albums"],
                  videos=r["videos"], playlists=r["playlists"])
        if r["errors"]:
            text += " " + tr("scan.errors", count=r["errors"])
        self.library_changed.emit()
        text += " " + self._start_transfer_if_possible(r["scan"], force_ask=force_ask)
        if r["scan"].videos:
            text += " " + self._start_video_if_possible([v.path for v in r["scan"].videos])
        self.message.emit(text.strip())

    # ------------------------------------------------------------------ check and fix tags on the iPod
    def device_tags_busy(self) -> bool:
        return self._dtag_task is not None

    def check_device_tags(self, tracks: list) -> None:
        """Compare the tags of these files on the iPod with MusicBrainz (the caller has asked the user first)."""
        device = self.active_device()
        if device is None or self._dtag_task is not None or not tracks:
            return
        key = str(self.ctx.settings.get("acoustid_key") or "").strip() or None

        def work(task: TaskContext):
            queries = device_tags.build_queries(device, tracks, task.token)
            suggestions, notes = enrichment.run_enrichment(
                queries, MusicBrainz(contact=self.ctx.settings.get("contact")), key, task.token,
                lambda n, total: task.report(n / max(total, 1), tr("enrich.progress", done=n, total=total)),
                correct=True)
            return device_tags.add_cue_suggestions(device, queries, suggestions), notes

        self._dtag_task = (self.ctx.tasks.submit(tr("tags.task_check"), work).info.id, "check")

    def apply_device_tags(self, suggestions: list, covers: bool = False, covers_online: bool = False,
                          reorganize_files: bool = False) -> None:
        device = self.active_device()
        chosen = [s for s in suggestions if s.accepted]
        if device is None or self._dtag_task is not None or not chosen:
            return
        known = self.device_tracks(device.uid) or []

        def work(task: TaskContext):
            from podbridge.artwork import smart
            from podbridge.device_manager import reorganize
            from podbridge.device_manager.albums import album_dir
            written, errors, backup = device_tags.apply_corrections(
                device, chosen, app_paths.backup_dir(), task.token,
                lambda n, total: task.report(n / max(total, 1), tr("tags.writing", done=n, total=total)))
            extra = {"moved": 0, "playlists": 0, "skipped": [], "covers": 0, "undo": None}
            if not (covers or reorganize_files):
                return written, errors, backup, extra
            folders = {album_dir(s.query.fingerprint) for s in chosen}
            rels = [t.rel for t in known if album_dir(t.rel) in folders]
            if reorganize_files and rels:
                task.report(None, tr("tags.task_move"))
                plan = reorganize.plan_moves(device, rels)
                moved, pls, move_errors, undo = reorganize.execute(device, plan, self.ctx.db, app_paths.backup_dir(),
                                                                   task.token)
                mapping = {a: b for a, b in plan.moves}
                rels = [mapping.get(r, r) for r in rels]
                errors += move_errors
                extra.update(moved=moved, playlists=pls, skipped=plan.skipped, undo=undo)
            if covers and rels:
                task.report(None, tr("tags.task_covers"))
                needs = smart.find_missing(device, device_tags.refresh_tracks(device, rels))
                mb = MusicBrainz(contact=self.ctx.settings.get("contact")) if covers_online else None
                smart.find_covers(device, needs, task.token, covers_online, mb)
                saved, cover_errors = smart.save_covers(device, needs)
                errors += cover_errors
                extra["covers"] = saved
            return written, errors, backup, extra

        self._dtag_task = (self.ctx.tasks.submit(tr("tags.task_apply"), work).info.id, "apply")

    # ------------------------------------------------------------------ Smart Artwork
    def artwork_busy(self) -> bool:
        return self._art_task is not None

    def scan_artwork(self) -> None:
        """Which album folders on the iPod have no cover picture (uses the last Device library scan)."""
        device = self.active_device()
        if device is None or self._art_task is not None:
            return
        tracks = self.device_tracks(device.uid)
        if tracks is None:
            self.message.emit(tr("artwork.scan_first"))
            self.scan_device_library()
            return
        self._art_task = (self.ctx.tasks.submit(tr("artwork.task_scan"), lambda _t: smart.find_missing(device, tracks)).info.id, "scan")

    def find_artwork(self, needs: list, online: bool) -> None:
        """Look for covers: embedded pictures first, then (online=True, user-approved) the Cover Art Archive."""
        device = self.active_device()
        if device is None or self._art_task is not None or not needs:
            return
        mb = MusicBrainz(contact=self.ctx.settings.get("contact")) if online else None

        def work(task: TaskContext):
            smart.find_covers(device, needs, task.token, online, mb,
                              lambda done, total: task.report(done / max(total, 1), tr("artwork.searching", done=done, total=total)))
            return needs

        self._art_task = (self.ctx.tasks.submit(tr("artwork.task_find"), work).info.id, "find")

    def save_artwork(self, needs: list) -> None:
        device = self.active_device()
        if device is None or self._art_task is not None or not needs:
            return
        self._art_task = (self.ctx.tasks.submit(tr("artwork.task_save"), lambda _t: smart.save_covers(device, needs)).info.id, "save")

    # ------------------------------------------------------------------ video (Experimental)
    def device_videos(self, uid: str) -> list | None:
        return self._device_videos.get(uid)

    def scan_device_videos(self) -> None:
        device = self.active_device()
        if device is None or self._video_list_task is not None:
            return
        self._video_list_task = (self.ctx.tasks.submit(tr("videos.task_list"), lambda _t: rv.list_device_videos(device)).info.id,
                                 device.uid)

    def _start_video_if_possible(self, paths: list[Path]) -> str:
        device = self.active_device()
        if device is None:
            return tr("videos.no_device")
        if resolve_destination(device, None, IMPLEMENTED).impossible:
            return tr("transfer.apple_only")
        if ffmpeg.find_tool("ffmpeg") is None or ffmpeg.find_tool("ffprobe") is None:
            return tr("videos.need_ffmpeg")
        self.send_videos(paths)
        return tr("videos.started", count=len(paths))

    def video_options(self, device: DeviceInfo) -> tuple[Destination, ...]:
        """Where videos can be sent on this iPod (Apple only when its database can be changed)."""
        usable = IMPLEMENTED if apple_transfer.database_problem(device) is None else frozenset({Destination.ROCKBOX})
        return resolve_destination(device, None, usable).options

    def video_destination(self, device: DeviceInfo) -> Destination | None:
        options = self.video_options(device)
        if not options:
            return None
        if len(options) == 1:
            return options[0]
        chosen = self.ctx.settings.get("video_destination")
        for o in options:
            if o.value == chosen:
                return o
        return Destination.ROCKBOX  # the older behaviour, until the user picks

    def send_videos(self, paths: list[Path]) -> None:
        """Convert videos and put them on the iPod: MPEG for Rockbox's MPEG Player (/Videos) and/or H.264 for the
        original Apple firmware (added to the iTunesDB). Verified; sources and existing files are never changed."""
        device = self.active_device()
        if device is None or not paths:
            return
        quality = self.ctx.settings.get("video_quality")
        dest = self.video_destination(device)
        if dest is None:
            return

        def work(task: TaskContext):
            result: dict = {}
            if dest in (Destination.ROCKBOX, Destination.BOTH):
                try:
                    result["report"] = rv.send_videos(
                        paths, device, self.ctx.db, task.token, quality, lambda f, text: task.report(f, text))
                except rv.NotEnoughSpace as exc:
                    result["no_space"] = (exc.need, exc.free)
            if dest in (Destination.APPLE, Destination.BOTH) and not task.token.cancelled:
                result["apple"] = apple_video.send_videos_apple(
                    paths, device, self.ctx.db, task.token, quality, app_paths.backup_dir(),
                    lambda f, text: task.report(f, text))
            return result

        self._video_task_ids.add(self.ctx.tasks.submit(tr("videos.task_name"), work).info.id)

    def _finish_video_send(self, info: TaskInfo) -> None:
        if info.state is TaskState.CANCELLED:
            self.message.emit(tr("transfer.cancelled"))
        elif info.state is TaskState.FAILED:
            self.message.emit(tr("videos.failed", error=info.error or "?"))
        else:
            parts = []
            if "no_space" in info.result:
                need, free = info.result["no_space"]
                parts.append(tr("transfer.no_space", need=format_bytes(need), free=format_bytes(free)))
            rep = info.result.get("report")
            if rep is not None:
                text = tr("videos.done", copied=rep.copied, existing=rep.already_present,
                          size=format_bytes(rep.bytes_copied))
                if rep.cancelled:
                    text = tr("transfer.cancelled")
                if rep.failed:
                    text += " " + tr("videos.failed_n", failed=len(rep.failed), error=rep.failed[0][1])
                parts.append(text)
            arep = info.result.get("apple")
            if arep is not None:
                if arep.db_error:
                    parts.append(tr("videos.apple_error", error=arep.db_error))
                elif arep.cancelled:
                    parts.append(tr("transfer.cancelled"))
                else:
                    text = tr("videos.apple_done", added=arep.added, existing=arep.already_present,
                              size=format_bytes(arep.bytes_copied))
                    if arep.failed:
                        text += " " + tr("videos.failed_n", failed=len(arep.failed), error=arep.failed[0][1])
                    parts.append(text)
                if arep.added:
                    self.read_apple_db()
            self.message.emit(" ".join(parts))
        self.scan_device_videos()

    def delete_device_videos(self, rels: list[str]) -> None:
        device = self.active_device()
        if device is None or not rels or self._video_delete_task_id is not None:
            return
        self._video_delete_task_id = self.ctx.tasks.submit(
            tr("cleanup.task_name"), lambda _t: rv.delete_device_videos(device, rels, self.ctx.db)).info.id

    # ------------------------------------------------------------------ photos (Experimental)
    def device_photos(self, uid: str) -> list | None:
        return self._device_photos.get(uid)

    def scan_device_photos(self) -> None:
        device = self.active_device()
        if device is None:
            return
        if self._photo_list_task is not None:
            self._photo_rescan = True
            return
        # placeholder first: a fast task can report "finished" before submit() returns
        self._photo_list_task = (-1, device.uid)
        task_id = self.ctx.tasks.submit(tr("photos.task_list"), lambda _t: rp.list_device_photos(device)).info.id
        if self._photo_list_task is not None:
            self._photo_list_task = (task_id, device.uid)

    def apple_photos_problem(self, device: DeviceInfo) -> str | None:
        """None when PodBridge can write photos for this iPod's original firmware, else a short reason."""
        folder = device.mount_point / "Photos"
        try:  # the check re-reads the photo files; repeat it only when they changed
            key = (device.uid, tuple((q.stat().st_mtime_ns, q.stat().st_size) for q in
                                     [folder / "Photo Database", *sorted((folder / "Thumbs").glob("*.ithmb"))]))
        except OSError:
            key = (device.uid, None)
        cached = self._photo_problem_cache.get(device.uid)
        if cached is not None and cached[0] == key:
            return cached[1]
        problem = app_photos.photos_problem(device)
        self._photo_problem_cache[device.uid] = (key, problem)
        return problem

    def apple_photos(self, device: DeviceInfo) -> list:
        """The pictures in the iPod's photo database (read from the files, which are small)."""
        return app_photos.list_apple_photos(device, self.ctx.db)

    def send_photos(self, paths: list[Path], system: str = "rockbox") -> str:
        """Add pictures to the iPod. Rockbox: baseline JPEG files in <iPod>/Photos. Apple firmware: thumbnails in the
        photo database. Both are verified and never overwrite anything."""
        device = self.active_device()
        if device is None:
            return tr("photos.no_device")
        if system == "apple":
            problem = app_photos.photos_problem(device)
            if problem:
                return tr("photos.apple_problem", error=problem)
        elif not device.rockbox.installed:
            return tr("photos.need_rockbox")
        if not paths:
            return ""

        def work(task: TaskContext):
            if system == "apple":
                return app_photos.send_photos(paths, device, self.ctx.db, task.token,
                                              lambda f, text: task.report(f, text), app_paths.backup_dir())
            return rp.send_photos(paths, device, self.ctx.db, task.token, lambda f, text: task.report(f, text))

        self._photo_task_ids.add(self.ctx.tasks.submit(tr("photos.task_name"), work).info.id)
        return tr("photos.started", count=len(paths))

    def _finish_photo_send(self, info: TaskInfo) -> None:
        if info.state is TaskState.CANCELLED:
            self.message.emit(tr("transfer.cancelled"))
        elif info.state is TaskState.FAILED:
            self.message.emit(tr("photos.failed", error=info.error or "?"))
        else:
            rep = info.result
            text = tr("photos.done", copied=rep.copied, existing=rep.already_present, size=format_bytes(rep.bytes_copied))
            if rep.cancelled:
                text = tr("transfer.cancelled")
            if rep.failed:
                text += " " + tr("photos.failed_n", failed=len(rep.failed), error=rep.failed[0][1])
            self.message.emit(text)
        self.scan_device_photos()

    def delete_device_photos(self, rels: list[str]) -> None:
        device = self.active_device()
        if device is None or not rels or self._photo_delete_task_id is not None:
            return
        self._photo_delete_task_id = self.ctx.tasks.submit(
            tr("cleanup.task_name"), lambda _t: rp.delete_device_photos(device, rels, self.ctx.db)).info.id

    def delete_apple_photos(self, image_ids: list[int]) -> None:
        """Remove pictures from the iPod's photo database (already confirmed)."""
        device = self.active_device()
        if device is None or not image_ids or self._photo_delete_task_id is not None:
            return
        self._photo_delete_task_id = self.ctx.tasks.submit(
            tr("cleanup.task_name"),
            lambda _t: app_photos.delete_apple_photos(device, list(image_ids), self.ctx.db, app_paths.backup_dir())).info.id

    # ------------------------------------------------------------------ transfer
    def _start_transfer_if_possible(self, scan, force_ask: bool = False) -> str:
        """Returns a sentence for the status line; may start a transfer in the background."""
        device = self.active_device()
        if device is None or not (scan.albums or scan.cue_sets):
            return tr("scan.no_transfer") if device is None else ""
        remembered = self.ctx.device_config.destination(device.uid)
        usable = IMPLEMENTED if apple_transfer.database_problem(device) is None else frozenset({Destination.ROCKBOX})
        res = resolve_destination(device, None if force_ask else remembered, usable)
        if res.impossible:
            return tr("transfer.apple_only")
        if res.needs_dialog:
            self._pending_destination = (device, scan, res.options)
            self.destination_choice_needed.emit(device, res.options)
            return ""
        return self._after_destination(device, scan, res.destination)

    def provide_destination_choice(self, choice, remember: bool = False) -> None:
        """choice: a Destination, or None to cancel the whole operation."""
        pending, self._pending_destination = self._pending_destination, None
        if pending is None:
            return
        device, scan, options = pending
        if choice is None or choice not in options:
            self.message.emit(tr("dest.cancelled"))
            return
        if remember:
            self.ctx.device_config.set_destination(device.uid, choice)
        self.message.emit(self._after_destination(device, scan, choice))

    def _after_destination(self, device: DeviceInfo, scan, dest) -> str:
        mode = self.ctx.settings.get("split_cue")
        if dest is Destination.APPLE:  # the original firmware cannot read CUE sheets: always cut into tracks
            return self._continue_transfer(device, scan, True, dest)
        if scan.cue_sets and mode == "ask":
            self._pending_cue = (device, scan, dest)
            self.cue_choice_needed.emit(len(scan.cue_sets))
            return ""
        return self._continue_transfer(device, scan, mode is not False, dest)

    def provide_cue_choice(self, choice: str | None, remember: bool = False) -> None:
        """choice: "split", "copy" or None (cancel)."""
        pending, self._pending_cue = self._pending_cue, None
        if pending is None:
            return
        device, scan, dest = pending
        if choice is None:
            self.message.emit(tr("cue.cancelled"))
            return
        if remember:
            self.ctx.settings.set("split_cue", choice == "split")
        self._continue_transfer(device, scan, choice == "split", dest)

    def _continue_transfer(self, device: DeviceInfo, scan, split: bool, dest) -> str:
        root = self.ctx.device_config.music_root(device.uid)
        if dest is not Destination.APPLE and root is None:  # only Rockbox needs a music folder
            self._pending = (device, scan, split, dest)
            self.music_root_needed.emit(device)
            return ""
        self._run_transfer(device, scan, root, split, dest)
        return ""

    def provide_music_root(self, chosen: Path | None) -> None:
        pending, self._pending = self._pending, None
        if pending is None:
            return
        device, scan, split, dest = pending
        if chosen is None:
            self.message.emit(tr("transfer.root_cancelled"))
            return
        try:
            root = self.ctx.device_config.set_music_root(device, chosen)
        except ValueError:
            self.message.emit(tr("transfer.root_outside", mount=str(device.mount_point)))
            return
        self._run_transfer(device, scan, root, split, dest)

    def _run_transfer(self, device: DeviceInfo, scan, music_root: str | None, split: bool = True,
                      dest: Destination = Destination.ROCKBOX) -> None:
        settings = self.ctx.settings

        def work(task: TaskContext) -> dict:
            staging = app_paths.cache_dir() / "staging" / uuid.uuid4().hex
            albums = list(scan.albums)
            ffmpeg_missing = False
            do_split = split
            try:
                if scan.cue_sets and do_split and ffmpeg.find_tool("ffmpeg") is None:
                    ffmpeg_missing = True  # cannot split: copy the image and its cue unchanged instead
                    do_split = False
                if scan.cue_sets and do_split:
                    for n, cs in enumerate(scan.cue_sets):
                        out = staging / f"cue{n}"
                        name = cs.sheet.title or cs.image.path.stem

                        def prog(done: int, total: int, title: str, name=name) -> None:
                            task.report(None, tr("cue.splitting", name=name, done=done, total=total))

                        split_cue(cs.sheet, cs.image.path, out, task.token, prog)
                        art = find_cover_bytes(cs.image.path, cs.image.folder_artwork)
                        if art:
                            (out / "cover.jpg").write_bytes(art)  # prepared (300x300 baseline) at write time
                        albums += scan_paths([out], cancel=task.token).albums
                else:
                    for cs in scan.cue_sets:  # copy image + UTF-8 cue unchanged
                        image = dataclasses.replace(
                            cs.image, title=cs.sheet.title or cs.image.path.stem,
                            track_no=None, disc_no=None, album=cs.sheet.title or cs.image.path.stem)
                        cs.image_for_plan = image  # type: ignore[attr-defined]
                        albums.append(ScannedAlbum(
                            album=image.album, album_artist=cs.sheet.performer or "Unknown Artist",
                            compilation=False, disc_count=1, tracks=[image]))
                albums, tag_patches = apply_overrides(self.ctx.db, albums)
                result: dict = {"ffmpeg_missing": ffmpeg_missing}

                def progress(fraction: float | None, text: str) -> None:
                    task.report(fraction, text)

                if dest in (Destination.ROCKBOX, Destination.BOTH):
                    plan = build_plan(albums, music_root)
                    if not do_split:
                        for cs in scan.cue_sets:
                            planned = next((f for f in plan.files if f.track is cs.image_for_plan), None)  # type: ignore[attr-defined]
                            if planned is None:
                                continue
                            folder, _, image_name = planned.dest_rel.rpartition("/")
                            cue_name = sanitize_component(cs.cue_path.stem, "album") + ".cue"
                            plan.extras.append((f"{folder}/{cue_name}", utf8_cue_bytes(cs.sheet, image_name)))

                    patches = None
                    if settings.get("replaygain") and ffmpeg.find_tool("ffmpeg") is not None:
                        prep = compute_replaygain(
                            plan, self.ctx.db, task.token,
                            lambda n, total: task.report(None, tr("replaygain.analyzing", done=n, total=total)))
                        patches = prep.patches
                    elif settings.get("replaygain"):
                        ffmpeg_missing = True
                    if tag_patches:
                        patches = patches or {}
                        for path, tags in tag_patches.items():
                            patches.setdefault(path, {}).update(tags)
                    try:
                        report = execute_plan(plan, device, self.ctx.db, task.token, progress,
                                              work_dir=staging / "conv", patches=patches,
                                              playlists=bool(settings.get("playlists")))
                    except NotEnoughSpace as exc:
                        return {"no_space": (exc.need, exc.free)}
                    if any("FFmpeg not found" in reason for _p, reason in report.failed):
                        ffmpeg_missing = True
                    result.update(report=report, plan=plan, ffmpeg_missing=ffmpeg_missing)
                if dest in (Destination.APPLE, Destination.BOTH) and not task.token.cancelled:
                    image_tracks = [cs.image_for_plan for cs in scan.cue_sets
                                    if not do_split and hasattr(cs, "image_for_plan")]
                    apple_albums = []
                    for a in albums:  # an unsplit CUE image would become one huge track: leave it out
                        keep = [t for t in a.tracks if not any(t is img for img in image_tracks)]
                        if keep:
                            apple_albums.append(dataclasses.replace(a, tracks=keep))
                    items = apple_transfer.plan_apple(apple_albums)
                    items += [apple_transfer.AppleItem(img, "skip", "CUE image was not split")
                              for img in image_tracks]
                    result["apple"] = apple_transfer.execute_apple(
                        items, device, self.ctx.db, task.token, app_paths.backup_dir(), progress,
                        work_dir=staging / "apple")
                    if any("FFmpeg not found" in why for _p, why in result["apple"].failed):
                        result["ffmpeg_missing"] = True
                return result
            finally:
                shutil.rmtree(staging, ignore_errors=True)

        handle = self.ctx.tasks.submit(tr("transfer.task_name"), work)
        self._transfer_task_ids.add(handle.info.id)

    def _finish_transfer(self, info: TaskInfo) -> None:
        if info.state is TaskState.FAILED:
            exc = info.error or ""
            self.message.emit(tr("scan.failed", error=exc))
            return
        if info.state is TaskState.CANCELLED:
            self.message.emit(tr("transfer.cancelled"))
            return
        if "no_space" in info.result:
            need, free = info.result["no_space"]
            self.message.emit(tr("transfer.no_space", need=format_bytes(need), free=format_bytes(free)))
            return
        parts: list[str] = []
        rep = info.result.get("report")
        if rep is not None:
            text = tr("transfer.done", copied=rep.copied, existing=rep.already_present,
                      skipped=rep.skipped_unsupported, size=format_bytes(rep.bytes_copied))
            if rep.cancelled:
                text = tr("transfer.cancelled")
            if rep.failed:
                text += " " + tr("transfer.failed_n", failed=len(rep.failed))
            if rep.heavy:
                text += " " + tr("transfer.heavy", count=rep.heavy)
            if rep.playlists:
                text += " " + tr("playlists.done", count=rep.playlists)
            if rep.tagged:
                text += " " + tr("replaygain.done", count=rep.tagged)
            if rep.superseded:
                text += " " + tr("cleanup.superseded", count=len(rep.superseded))
            parts.append(text)
        ap = info.result.get("apple")
        if ap is not None:
            if ap.cancelled:
                parts.append(tr("transfer.cancelled"))
            elif ap.db_error:
                parts.append(tr("transfer.apple_db_error", error=ap.db_error))
            else:
                parts.append(tr("transfer.apple_done", added=ap.added, converted=ap.converted,
                                existing=ap.already_present, size=format_bytes(ap.bytes_copied)))
            if ap.covers:
                parts.append(tr("transfer.apple_covers", count=ap.covers))
            elif ap.cover_note:
                parts.append(tr("transfer.apple_covers_failed", error=ap.cover_note))
            if ap.skipped:
                parts.append(tr("transfer.apple_skipped", count=len(ap.skipped)))
            if ap.failed:
                parts.append(tr("transfer.apple_failed", count=len(ap.failed)))
        text = " ".join(parts)
        if info.result.get("ffmpeg_missing"):
            text += " " + tr("ffmpeg.missing")
        self.message.emit(text)
        self.scan_device_library()  # show what is on the iPod now
        if info.result.get("apple") is not None and info.result["apple"].added:
            self.read_apple_db()  # the Apple database changed

    # ------------------------------------------------------------------ eject
    def eject_active_device(self) -> None:
        device = self.active_device()
        if device is None:
            return
        if any(not t.state.finished for t in self.ctx.tasks.tasks()):
            self.message.emit(tr("eject.transfer_running"))
            return

        def work() -> None:
            self._ejected.emit(eject_device(device), device.name)

        threading.Thread(target=work, name="eject", daemon=True).start()

    def _on_ejected(self, result, name: str) -> None:
        if result.ok:
            self.message.emit(tr("eject.ok", name=name))
            self.poll_devices()
        elif result.reason == "busy":
            self.message.emit(tr("eject.busy", name=name))
        elif result.reason == "simulated":
            self.message.emit(tr("eject.simulated"))
        else:
            self.message.emit(tr("eject.failed", name=name, error=result.detail or "?"))

    # ------------------------------------------------------------------ ffmpeg
    def ffmpeg_available(self) -> bool:
        return ffmpeg.find_tool("ffmpeg") is not None

    def install_ffmpeg(self) -> None:
        """Download FFmpeg (the caller has already asked the user). Windows only."""
        if self._ffmpeg_task_id is not None:
            return

        def work(task: TaskContext) -> None:
            ffmpeg_install.install_ffmpeg(app_paths.data_dir() / "ffmpeg", task.token, task.report)

        self._ffmpeg_task_id = self.ctx.tasks.submit(tr("ffmpeg.task_name"), work).info.id

    def fpcalc_available(self) -> bool:
        return acoustid.find_fpcalc() is not None

    def install_fpcalc(self) -> None:
        """Download fpcalc (the caller has already asked the user). Windows only."""
        if self._fpcalc_task_id is not None:
            return

        def work(task: TaskContext) -> None:
            fpcalc_install.install_fpcalc(app_paths.data_dir() / "chromaprint", task.token, task.report)

        self._fpcalc_task_id = self.ctx.tasks.submit(tr("fpcalc.task_name"), work).info.id

    # ------------------------------------------------------------------ tag suggestions
    def start_enrichment(self) -> None:
        """Look up missing tags for the library on MusicBrainz (the caller has asked the user first)."""
        if self._enrich_task_id is not None:
            return
        rows = self.ctx.db.conn.execute(
            "SELECT path, fingerprint, title, artist, album, album_artist, year, duration_s, inferred_fields, "
            "has_artwork FROM tracks").fetchall()
        queries = [enrichment.TrackQuery(
            Path(r["path"]), r["fingerprint"], r["title"], r["artist"], r["album"], r["album_artist"], r["year"],
            r["duration_s"], frozenset(filter(None, (r["inferred_fields"] or "").split(","))), bool(r["has_artwork"]))
            for r in rows if Path(r["path"]).is_file()]
        key = str(self.ctx.settings.get("acoustid_key") or "").strip() or None

        def work(task: TaskContext):
            return enrichment.run_enrichment(
                queries, MusicBrainz(contact=self.ctx.settings.get("contact")), key, task.token,
                lambda n, total: task.report(n / max(total, 1), tr("enrich.progress", done=n, total=total)))

        self._enrich_task_id = self.ctx.tasks.submit(tr("enrich.task_name"), work).info.id

    def apply_suggestions(self, suggestions: list) -> None:
        """Store the accepted suggestions (and fetch cover art for albums that have none)."""
        accepted = [s for s in suggestions if s.accepted]
        if not accepted or self._save_task_id is not None:
            return

        def work(task: TaskContext) -> int:
            mb = MusicBrainz(contact=self.ctx.settings.get("contact"))
            covers: dict[str, str | None] = {}
            for n, s in enumerate(accepted, 1):
                task.report(n / len(accepted), tr("enrich.saving", done=n, total=len(accepted)))
                mbid = s.candidate.release_mbid
                cover = None
                if mbid and not s.query.has_artwork:
                    if mbid not in covers:
                        try:
                            data = mb.front_cover(mbid)
                        except LookupError_:
                            data = None
                        if data:
                            target = app_paths.cache_dir() / "covers" / f"{mbid}.jpg"
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(data)
                            covers[mbid] = str(target)
                        else:
                            covers[mbid] = None
                    cover = covers[mbid]
                save_override(self.ctx.db, s.query.fingerprint, s.proposed, cover, s.candidate.source)
            return len(accepted)

        self._save_task_id = self.ctx.tasks.submit(tr("enrich.task_name"), work).info.id

    def remove_library_tracks(self, ids: list[int]) -> int:
        """Remove tracks from PodBridge's library list. Files on disk and on the iPod are not touched."""
        removed = self.ctx.library.remove_tracks(ids)
        self.library_changed.emit()
        self.message.emit(tr("songs.removed", count=removed))
        return removed

    # ------------------------------------------------------------------ device library
    def device_tracks(self, uid: str) -> list[DeviceTrack] | None:
        """Result of the last scan of this device (None if it has not been scanned yet)."""
        return self._device_tracks.get(uid)

    def scan_device_library(self) -> None:
        device = self.active_device()
        if device is None or self._scan_task is not None:
            return

        def work(task: TaskContext) -> list[DeviceTrack]:
            return scan_device_library(
                device, task.token,
                lambda seen: task.report(None, tr("device_library.scanning", done=seen)))

        self._scan_task = (self.ctx.tasks.submit(tr("device_library.task_name"), work).info.id, device.uid)
        self.device_library_scanning.emit(True)

    def delete_device_files(self, rels: list[str], redirect: dict[str, str] | None = None) -> None:
        """Delete these files from the iPod (the caller has already asked the user to confirm)."""
        device = self.active_device()
        if device is None or not rels or self._delete_task_id is not None:
            return

        def work(task: TaskContext):
            return delete_files(device, rels, self.ctx.db, redirect, app_paths.backup_dir() / "playlists-before-cleanup")

        self._delete_task_id = self.ctx.tasks.submit(tr("cleanup.task_name"), work).info.id

    def find_cue_images(self, done) -> None:
        """Albums stored as one file + CUE on the active iPod; ``done(task_info)`` gets the list."""
        device = self.active_device()
        if device is None:
            return
        from podbridge.device_manager import cue_split
        self.run_job(tr("cue.scanning"), lambda t: cue_split.find_images(device, t.token), done)

    def split_cue_images(self, images: list, delete_original: bool, done) -> None:
        """Cut the chosen albums into tracks (and optionally remove the originals afterwards)."""
        device = self.active_device()
        if device is None or not images:
            return
        from podbridge.device_manager import cue_split

        def work(task: TaskContext):
            result = {"done": 0, "removed": 0, "errors": []}
            for n, image in enumerate(images):
                try:
                    res = cue_split.split_image(
                        device, image, task.token,
                        lambda f, text, n=n, image=image: task.report((n + f) / len(images), f"{image.title}: {text}"),
                        app_paths.backup_dir().parent)
                    result["done"] += 1
                    if delete_original:
                        errs = cue_split.remove_original(device, res, self.ctx.db)
                        result["errors"] += errs
                        result["removed"] += 0 if errs else 1
                except Exception as exc:  # noqa: BLE001 - one album failing must not stop the rest
                    result["errors"].append(f"{image.title}: {exc}")
            return result

        self.run_job(tr("cue.task"), work, done)

    def repair_playlists(self, done) -> None:
        """Redirect playlist entries whose file is missing to the same song elsewhere on the iPod."""
        device = self.active_device()
        tracks = self.device_tracks(device.uid) if device else None
        if device is None or not tracks:
            return
        from podbridge.playlists import device_playlists as dpl
        self.run_job(tr("diag.repair_task"),
                     lambda _t: dpl.repair_missing(device, tracks, app_paths.backup_dir() / "playlists-before-repair"), done)

    # ------------------------------------------------------------------ Apple database (read-only)
    def apple_db(self, uid: str) -> AppleDB | str | None:
        """Parsed iTunesDB, an error text, or None when not read yet."""
        return self._apple_db.get(uid)

    def apple_videos(self, uid: str) -> list:
        """The videos in the iPod's Apple database (empty when it is not read yet)."""
        db = self._apple_db.get(uid)
        return [t for t in db.tracks if t.is_video] if isinstance(db, AppleDB) else []

    def has_apple_db(self, device: DeviceInfo) -> bool:
        return itunesdb_path(device).is_file()

    def read_apple_db(self) -> None:
        """Read (never write) the iPod's iTunesDB in the background."""
        device = self.active_device()
        if device is None or self._apple_task is not None:
            return

        def work(task: TaskContext) -> AppleDB:
            try:
                return read_itunesdb(device)
            except ITunesDBError as exc:
                raise RuntimeError(str(exc)) from exc

        # placeholder first: a fast task can report "finished" before submit() returns
        self._apple_task = (-1, device.uid)
        task_id = self.ctx.tasks.submit(tr("apple_db.task_name"), work).info.id
        if self._apple_task is not None:
            self._apple_task = (task_id, device.uid)

    def apple_db_problem(self, device: DeviceInfo) -> str | None:
        """None when PodBridge can change this iPod's database, else a short reason."""
        return apple_transfer.database_problem(device)

    def delete_apple_tracks(self, track_ids: list[int]) -> None:
        """Remove these tracks from the iPod's Apple database and delete their files (already confirmed)."""
        device = self.active_device()
        if device is None or not track_ids:
            return

        def work(task: TaskContext):
            return apple_transfer.remove_from_ipod(device, list(track_ids), self.ctx.db, app_paths.backup_dir())

        def done(info: TaskInfo) -> None:
            if info.state is not TaskState.SUCCEEDED:
                self.message.emit(tr("apple_db.delete_error", error=info.error or "?"))
            else:
                rep = info.result
                if rep.db_error:
                    parts = [tr("apple_db.delete_error", error=rep.db_error)]
                else:
                    parts = [tr("apple_db.deleted", count=rep.removed, files=rep.files_deleted)]
                    if rep.files_failed:
                        parts.append(tr("apple_db.delete_files_failed", count=len(rep.files_failed)))
                    parts += [tr("apple_db.delete_note", note=n) for n in rep.notes]
                self.message.emit(" ".join(parts))
            self.read_apple_db()

        self.run_job(tr("apple_db.delete_task"), work, done)

    def apple_playlists(self, device: DeviceInfo) -> list:
        """The playlists in the iPod's Apple database (empty when it cannot be read)."""
        try:
            return apple_transfer.read_playlists(device)
        except Exception:  # noqa: BLE001 - an unreadable database just means no playlists to offer
            return []

    def edit_apple_playlists(self, edit, ok_message: str) -> None:
        """Run a ``dbplaylist`` change on the iPod's database in the background and report the result."""
        device = self.active_device()
        if device is None:
            return

        def work(task: TaskContext):
            return apple_transfer.edit_playlists(device, edit, app_paths.backup_dir())

        def done(info: TaskInfo) -> None:
            if info.state is not TaskState.SUCCEEDED:
                self.message.emit(tr("apple_pl.error", error=info.error or "?"))
            else:
                self.message.emit(ok_message)
            self.read_apple_db()

        self.run_job(tr("apple_pl.task"), work, done)

    # ------------------------------------------------------------------ listening statistics
    def plays(self, uid: str) -> list[Play] | None:
        return self._plays.get(uid)

    def read_plays(self) -> None:
        """Read the Rockbox playback logs (read-only) in the background."""
        device = self.active_device()
        if device is None or self._plays_task is not None:
            return
        self._plays_task = (self.ctx.tasks.submit(tr("stats.task_name"), lambda task: read_device_plays(device)).info.id,
                            device.uid)
