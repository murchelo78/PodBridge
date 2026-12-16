# Roadmap
Legend: ✅ Implemented+tested · 🧪 Experimental · 📅 Planned · ⛔ Unsupported

## Phase 1 — Foundation (current)
- ✅ Project structure, settings, SQLite + migrations, i18n (en/pl/uk/ru), logging
- ✅ Background task system (progress, cancel)
- ✅ Device profiles, detection, simulator, destination logic
- ✅ Modern UI shell (light/dark), drag-and-drop, scanner, library view
- 🧪 Windows/macOS drive enumeration (written, not run on those OSes)
- 📅 Still open for Phase 1 closure: real-hardware detection test on Windows with a physical iPod

## Phase 2 — Rockbox music management (in progress)
- 🧪 Done (Experimental, not yet hardware-tested): verified copy, folder organisation, cover.jpg, metadata backup, music-root memory
- 📅 Next: safe eject (Windows), FFprobe/FFmpeg conversion for unsupported formats, CUE splitting (+ charset detection), tag cleanup, MusicBrainz/AcoustID, ReplayGain, Smart Mix, `.m3u8` playlists
- ⛔ Out of scope: ripping/downloading from streaming services or Soulseek, also via plugins; yt-dlp/ytmusicapi only after a terms-of-service review
- 📅 Later (Phase 2c): provider plugin system (`BaseAlbumProvider`: `search_albums`, `fetch_album`) with built-in local-folder/NAS provider; plugins are user-installed code and will need an explicit trust prompt

Audio compatibility (FFprobe), conversion, metadata/artwork (MusicBrainz, CAA, AcoustID), folder organisation, transfer queue, verified transfers, safe eject, destination dialog.
## Phase 3 — Apple firmware 📅
iTunesDB/ArtworkDB parsing, backups, read-only library, safe writing, verified sync. Done (Experimental): iTunesDB audio writing for a Video 5G. Covers via ArtworkDB written (Experimental; verified on one 5G, including an album sent from the app). Removing tracks, playlists, MP3 passthrough and video (H.264 .m4v) for the Apple firmware implemented (Experimental; each verified on one 5G). Photos (Rockbox JPEG, Apple photo database) written, Experimental, verified on one 5G (TV out not tried). Next: other lossy formats, other generations, installer.
## Phase 4 — Video 📅  ## Phase 5 — Statistics & Wrapped 📅  ## Phase 6 — Rockbox tools 📅
## Phase 7 — Player, diagnostics, smart playlists, Smart Sync, backup/recovery 📅
## Phase 8 — Hardware testing, installer (PyInstaller + Inno Setup), docs, packaging 📅

## Phase 2b - Implemented (hardware tests pending)
CUE split, DSD conversion, tag clean-up, safe eject (Experimental).

## Phase 2c - Implemented / Experimental (hardware tests pending)
ReplayGain, album playlists, 5-band Rockbox equalizer (Experimental), MusicBrainz/AcoustID suggestions (Experimental), plugin interface (Experimental). Search UI for plugins: Experimental (Sources page). Out of scope: downloading from streaming sites, ripper sources.

## Status as of 0.5 (owner-tested on one iPod Video 5G, Rockbox 4.0)
- ✅ Rockbox copy, CUE split, DSD to FLAC, safe eject, drag & drop, Songs/Albums/Artists, Device library, iPod playlists (hardware-confirmed by the owner)
- 🧪 MusicBrainz + Cover Art Archive + AcoustID (live-checked on one album), fpcalc download, ReplayGain, EQ, per-album m3u8
- 🧪 Phase 3a: read-only iTunesDB viewer; Phase 5a: listening statistics from the Rockbox playback log
- 📅 Next: delete files on the iPod (with confirmation), tidy wrongly-placed folders, Apple `Play Counts` / Rockbox `database_idx.tcd` statistics, ArtworkDB read, Apple DB writing (needs backup/validate/temp/rollback), Wrapped, video, installer, licensing decision (Mutagen is GPL)

## Status as of 0.6 (owner-tested on one iPod Video 5G, Rockbox 4.0)
- ✅ Check & fix tags (strict matching), covers, tags from CUE, tidy folders, split by CUE on the iPod, Diagnostics, Backup/Restore, Rockbox Manager (read-only), Wrapped, accent colours
- 🧪 Remove duplicates with playlist redirect, Sources page + plugins (folder/NAS provider built in)
- 📅 Next: undo buttons for tag fixes and folder tidy-up (functions exist), preview before tidy-up, installer, Apple DB writing, ArtworkDB, statistics from Apple Play Counts
- Licensing decided: GPL-3.0-or-later, open source only

## Status as of 0.7 (owner-tested on one iPod Video 5G, Rockbox 4.0 + original Apple firmware)
- 🧪 Apple firmware writing: music (ALAC/AAC, MP3 copied as is), covers, playlists, removing tracks, video (H.264 .m4v), photos (ithmb + Photo Database) - each with backup, validation, temp+commit and rollback; shown working on the owner's iPod
- 🧪 Rockbox photos (baseline JPEG in /Photos); Rockbox / Apple firmware tabs on Videos, Photos and Playlists
- 📅 Next: undo buttons for tag fixes and folder tidy-up, preview before tidy-up, installer, statistics from Apple Play Counts, MP3 VBR test, TV-out photos test
