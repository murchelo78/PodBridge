# Third-party software

PodBridge is licensed under GPL-3.0-or-later (see `LICENSE`). It uses:

| Component | Licence | How it is used |
|---|---|---|
| PySide6 / Qt | LGPL-3.0 | Python dependency, dynamically linked |
| Mutagen | GPL-2.0-or-later | Python dependency (tags) |
| Pillow | MIT-CMU (HPND) | Python dependency (cover images) |
| charset-normalizer | MIT | Python dependency (text encodings) |
| FFmpeg | LGPL/GPL (depends on the build) | Separate program, started as a process; optional download on click |
| Chromaprint `fpcalc` | LGPL-2.1+ | Separate program, optional download on click |
| MusicBrainz, Cover Art Archive, AcoustID | Web services | Contacted only when you click a lookup button and agree in the dialog |

PodBridge is not affiliated with Apple, the Rockbox project, MusicBrainz or the other projects above.
"iPod" is a trademark of Apple Inc.
