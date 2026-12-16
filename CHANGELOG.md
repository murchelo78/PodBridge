# Changelog
## 0.7.0 - Apple firmware, Photos, system tabs

- Maintenance: version number is now correct everywhere (it said 0.1.0), package descriptions match what is implemented, a duplicated block in Wrapped was removed, the CUE-split progress shows the right album, unused imports removed.
- Tests run on GitHub for every push and pull request (lint for real errors + pytest); UI tests no longer depend on running as administrator.
- Experimental: **Photos** (new page). Rockbox tab: pictures are fitted inside 640x480, rotated by their EXIF tag and saved as baseline JPEG in `/Photos` with verification, never overwriting (for Rockbox's Image Viewer); photos can be deleted from the page. Apple firmware tab (iPod Video 5G/5.5G only): PodBridge makes the four thumbnail sizes the original firmware uses (50x41, 130x88, 320x240 RGB565 and 720x480 UYVY for TV out) and writes them into `Photos/Thumbs/F10xx_1.ithmb` plus a new `Photos/Photo Database` (backup first, temp files, re-read check, rollback; a database that PodBridge did not write is left alone). The format follows the public description of the format, not a real file. Verified on the owner's iPod Video 5G (Rockbox photos open in the Image Viewer; Apple firmware shows the thumbnails in the Photos menu and opens a photo full screen); TV out was not tried. Deleting a photo removes it from the database; its thumbnail space stays unused.
- Playlists page shows the playlists of one system per tab; on the Apple tab ordinary playlists can be created (with their first tracks), extended, reordered, shortened and deleted.
- Device library, Apple database view: the Rockbox-file tools (tag check, duplicates, CUE split) are hidden there.
- Fixed a rare race where a very fast background task (reading the Apple database, listing photos) could finish before it was registered and its result was lost.
- Experimental: **Video for the Apple firmware** (Videos page > "Send to": Apple firmware / Rockbox / Both). Converts to H.264 Baseline Level 1.3 `.m4v`, at most 320x240 with both sides a multiple of 16 (no black bars: bars of 30 px caused block errors on the 5G), copies into `iPod_Control/Music` with verification and adds the file to `iTunesDB` as a movie (backup first, rollback on error). Shown under Videos on the owner's iPod Video 5G.
- Videos, Photos and Playlists pages now have two tabs, **Rockbox** and **Apple firmware**, like the Device library, so the two systems are never mixed. On Videos the tab also chooses where new videos go. Videos deletes them: Rockbox files from `/Videos`, Apple ones through the database removal (confirmation, backup, rollback). Verified on the owner's iPod Video 5G.
- Albums fetched from a source (plugin / music folder) always ask "Rockbox / Apple firmware / both", even when an answer was remembered for the iPod. Verified on the owner's iPod.
- Experimental: **Playlists in the Apple database** (Device library > Apple database > "Add to playlist" / "Playlists…"): create a playlist from the selected tracks, add tracks, rename, delete. Built-in lists (Purchased, Voice Memos), smart playlists and the master list are never changed. Same safety as the other database changes (backup, validation, atomic replace, rollback). Verified on the owner's iPod Video 5G.
- Experimental: **MP3 for the Apple firmware**: MP3 files are copied as they are (no conversion). One CBR file verified on the owner's iPod Video 5G; VBR untested.
- Experimental: **Remove tracks from the Apple database** (Device library > Apple database > "Delete from iPod…"). Cleans the track list, every playlist, the album entry, the master playlist's sort and jump tables, the artwork database and the `Play Counts` entry, then deletes the audio files that no other track uses; backup first, temp files, verification and rollback; asks for confirmation. Verified on the owner's iPod Video 5G. Thumbnail slots of removed covers stay unused in the `.ithmb` files.
- Experimental: **Apple firmware support (audio and covers)**. Dropping music onto an iPod that has both Rockbox and the original firmware asks where it should go (Rockbox / Apple firmware / both, optionally remembered per iPod and changeable in Settings). For the Apple firmware lossless files are converted to ALAC, copied with SHA-256 verification into `iPod_Control/Music`, and added to `iTunesDB` (backup first, temp file, comparison with the old database, rollback). Verified on one iPod Video 5G (one track, then a 12-track album). Covers: pictures from the tags or the album folder go into `ArtworkDB` / `F1028_1.ithmb` / `F1029_1.ithmb` (appended, never rewritten; stale cover links in old tracks are reset so no track shows another's cover); if the iPod has no artwork database in the known format the music is still added and PodBridge says covers were skipped. Verified on one iPod Video 5G: two albums by hand-applying the same code, then an album sent from the app with its cover. Not yet: video, other lossy formats, hash-signed databases (Classic, Nano 3G+).

## 0.6.0

- Experimental: Sources page — search albums in a music folder/NAS or trusted plugins and send one to the iPod through the normal import pipeline (tags, cover, ReplayGain). Not yet hardware-tested.
- Device library: Albums (cover grid), Artists, Songs, Apple database views; remove duplicates / delete selected from the iPod (with confirmation).
- Transfers no longer create a second copy of a source already sent to another folder.
- Videos (Experimental): convert to MPEG-1 + MP2 `.mpg` 320x240 for Rockbox's MPEG Player and copy to `/Videos` with verification. Tested on one iPod Video 5G (Rockbox 4.0): Low quality plays well, High stutters; default is Low.
- Sidebar sections restyled.
- Smart Artwork, "Check & fix tags" (MusicBrainz + CUE sheets, optional covers, optional move into Artist/Album folders with playlist update and undo log) - Experimental, not yet tested on real hardware beyond the owner's iPod.
- Settings: accent colour (8 presets).
- Backup and Recovery: create/browse/restore/delete snapshots of Rockbox config, EQ, playlists and Apple DB (a safety snapshot is taken before every restore). Experimental.
- Diagnostics: read-only health check with exportable report. Experimental.
- PodBridge Wrapped: year in review (top artist/tracks/albums, listening rhythm, streak) from the Rockbox playback log; cards can be saved as PNG. Experimental.
- Duplicate removal and Diagnostics "Repair playlists" keep playlists pointing at existing files.
- Split by CUE (Device library): cuts whole-album images on the iPod into lossless FLAC tracks with tags from the CUE sheet; originals are removed only on request after verification. Experimental.
- Rockbox Manager: read-only overview of the Rockbox install (no firmware or bootloader writing). Experimental.

## 0.5.0 - Statistics and fpcalc
- Experimental: Listening Statistics page from the Rockbox playback log (`.rockbox/playback.log`, `playback_old.log`):
  plays (at least half heard), listening time, top tracks/artists/albums, plays by hour and weekday.
  Checked on one real log (1150 lines). Apple `Play Counts` and Rockbox `database_idx.tcd` are not read yet.
- Optional in-app download of Chromaprint `fpcalc` (pinned SHA-256, only on click) for AcoustID.

## 0.4.0 - Phase 3a (iTunesDB, read-only)
- Experimental: read-only parser for `iPod_Control/iTunes/iTunesDB` (tracks, playlists, play counts); shown in
  Device library > "Apple database". Verified on one real iPod Video 5G database (9 tracks, 4 playlists); other
  generations and large databases untested. Writing to the database is NOT implemented.
- Library shows MusicBrainz-approved tags; Albums/Artists pages; Playlists page; remove from library.
- MusicBrainz: retry on 503, optional contact in User-Agent, better ranking, no wrong-artist matches.

## 0.3.1 - Phase 2c

- Added: ReplayGain 2.0 (EBU R128 through FFmpeg, -18 LUFS reference). Track and album values are written into the copy on the iPod only (MP3, FLAC, Ogg Vorbis, M4A), never into source files; files that already carry ReplayGain are skipped. Album gain is estimated from track loudness weighted by duration. Status: Implemented (tested on generated files; playback gain in Rockbox not yet checked on hardware).
- Added: one `.m3u8` playlist per copied album in `/Playlists` (UTF-8 without BOM, relative paths with `/`). Playlists PodBridge did not create are never overwritten. Status: Implemented (not yet opened on the iPod).
- Added: Rockbox equalizer page. Rockbox has 5 bands (low shelf, 3 peaks, high shelf), so this is a 5-band editor with an interactive curve, automatic `eq precut` and presets read/written in `.rockbox/eqs/`. Format taken from the `config.cfg` of a real Rockbox 4.0 iPod. Status: Experimental (response curve approximates Rockbox's filters; presets not yet loaded on hardware).
- Added: MusicBrainz / AcoustID / Cover Art Archive suggestions for missing tags and covers, with a consent prompt and a review dialog; approved suggestions are applied to the iPod copy and folder layout, never to the source. Status: Experimental (written from the API documentation and tested with simulated responses only; not yet run against the live services).
- Added: album-source plugin interface (`BaseAlbumProvider`), built-in local folder / NAS provider, and a trust prompt (SHA-256 per plugin file) for user plugins. No search interface yet. Status: Experimental.
- Not added by design: downloading from YouTube/SoundCloud and ripper-style sources.

## 0.3.0 - Phase 2b

- Added: CUE splitting for single-image albums (FLAC per track, tags from the sheet). Encodings UTF-8/BOM, Windows-1250/1251/1252 detected. Setting `split_cue` (default on); when off, the image and a UTF-8 .cue are copied unchanged. Status: Implemented (tested on generated files only).
- Added: DSD (.dsf) -> FLAC 44.1 kHz/16-bit conversion through FFmpeg for Rockbox. Status: Implemented (tested with a generic conversion path, not with real DSD files).
- Added: conservative tag clean-up and "Artist - Title" filename fallback.
- Added: safe eject. Status: Experimental (Windows path untested on hardware).
- Added: CUE choice dialog (split / copy as one file / remember), setting "CUE images" (ask, always, never). CUE sheets naming `.wav`/`.ape` now resolve to the `.flac` image in the folder. Without FFmpeg the image and a UTF-8 .cue are copied unchanged.
- Added: drag and drop anywhere in the window; warning when running as administrator (Windows blocks Explorer drops). Status: Tested on the developer's Windows 11 machine.
- Added: optional FFmpeg download (LGPL build, SHA-256 checked, only on user click) in Settings. Status: Implemented.
- Added: `start_podbridge.bat` launcher.
- New dependency: charset-normalizer. FFmpeg is needed for CUE/DSD (`winget install Gyan.FFmpeg`).

## 0.2.1 — 2026-12-12
- New streaming-style UI (dark by default, light variant): rounded panels, green accent, device header with art, album thumbnails, pill buttons, transfer bar at the bottom (progress, speed, ETA, cancel), page fade transitions.
- Transfer progress now updates inside large files (copy + read-back verification).
## 0.2.0 — 2026-12-12 (Phase 2a, unreleased)
- Experimental: verified bit-for-bit transfer to Rockbox iPods (`<MusicRoot>/<Artist>/<Album>/<NN> - <Title>.<ext>`), temp file + SHA-256 read-back + atomic rename, never overwrites, free-space check, resumable (already-present files are skipped via the `transfers` table).
- Music folder on the iPod is asked once per iPod and remembered.
- `cover.jpg` per album: 300x300 centre-cropped baseline RGB JPEG (embedded art, then folder art).
- Silent metadata backup on connect (iTunesDB, ArtworkDB, Play Counts, SysInfo, `.rockbox/*.cfg`, `eqs/`), last 5 snapshots, skipped when unchanged.
- Manual model assignment when the device does not report one (labelled as user-chosen).
- Windows volume serial used as a stable fallback device id.
- Not yet: conversion of unsupported formats, MusicBrainz lookups, CUE splitting, safe eject, Apple firmware.
## 0.1.0 — 2026-12-10 (Phase 1, unreleased)
Initial foundation: UI shell, device detection + simulator, scanner, library, tasks, settings, i18n (en/pl/uk/ru), docs. No device writes.

- Experimental: portable Windows build (PyInstaller folder + `portable.txt`), `build_windows.bat`, GitHub Actions workflow. Built and started on Linux only; the Windows .exe is not yet tested.

- Docs: README notes the Smart App Control limitation of the unsigned portable build and the run-from-source alternative.
