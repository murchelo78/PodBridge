# Changelog
## 0.6.0 - unreleased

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
