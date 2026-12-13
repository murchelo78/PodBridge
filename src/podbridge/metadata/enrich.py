"""Suggest missing tags from MusicBrainz / AcoustID. Suggestions are only proposals: the user reviews
them, and approved ones are stored as overrides that are applied to the iPod copy (never the source)."""

from __future__ import annotations

import difflib
import re
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from podbridge.core.tasks import CancelToken
from podbridge.metadata import acoustid
from podbridge.metadata.musicbrainz import Candidate, LookupError_, MusicBrainz

log = logging.getLogger(__name__)

FIELDS = ("title", "artist", "album", "album_artist", "year")
MIN_SCORE = 85  # MusicBrainz search score (0-100) needed before a suggestion is offered
_LOOKUP_FIELDS = ("title", "artist", "album")


@dataclass
class TrackQuery:
    path: Path
    fingerprint: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    year: int | None = None
    duration_s: float | None = None
    inferred: frozenset[str] = frozenset()
    has_artwork: bool = True

    def missing(self) -> list[str]:
        return [f for f in FIELDS if getattr(self, f) in (None, "") or f in self.inferred]


@dataclass
class Suggestion:
    query: TrackQuery
    candidate: Candidate
    proposed: dict[str, object] = field(default_factory=dict)  # only fields that would be filled in / changed
    accepted: bool = True
    previous: dict[str, object] = field(default_factory=dict)  # current values of the changed fields (correction mode)


def needs_lookup(q: TrackQuery, correct: bool = False) -> bool:
    if correct:  # check everything that has at least something to search by
        return bool(q.title or q.album)
    return any(f in q.missing() for f in _LOOKUP_FIELDS)


_BRACKETS = re.compile(r"[\[(][^\])]*[\])]")
_FORMAT_WORDS = re.compile(r"\b(dsf|dff|dsd\d*|flac|mp3|wav|ape|hi-?res|remaster(ed)?|24bit|16bit|24-bit|16-bit|vinyl)\b", re.I)


def clean_album(album: str | None) -> str | None:
    """Album name for searching: drop [..]/(..) notes (mastering, year, edition) and format words from folder names."""
    if not album:
        return None
    text = _FORMAT_WORDS.sub(" ", _BRACKETS.sub(" ", album))
    text = re.sub(r"\s+", " ", text).strip(" -_.")
    return text or None


def _similar(a: str | None, b: str | None) -> float:
    return difflib.SequenceMatcher(None, (a or "").casefold(), (b or "").casefold()).ratio()


def _pick(q: TrackQuery, candidates: list[Candidate]) -> Candidate | None:
    good = [c for c in candidates if c.score >= MIN_SCORE]
    # A known title must resemble the result's title, otherwise the match is probably wrong.
    # Title and artist must resemble the result even when they were only guessed from file/folder names:
    # a wrong suggestion is worse than none.
    if q.title:
        good = [c for c in good if _similar(q.title, c.title) >= 0.8]
    if q.artist:
        good = [c for c in good if _similar(q.artist, c.artist) >= 0.6]
    return max(good, key=lambda c: (c.score, -c.rank, -(c.year or 9999)), default=None)


def _marks(text: object) -> str:
    """Bracketed notes of a title or album ("Video Mix", "Remastered"), normalised for comparison."""
    return "|".join(sorted(_norm(m) for m in _BRACKETS.findall(str(text or ""))))


def _norm(value: object) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").casefold())


CONFIDENT = 95  # correction mode: rows below this score start unticked in the review


def build_correction(q: TrackQuery, cand: Candidate) -> Suggestion | None:
    """Like build_suggestion, but also proposes changing values that differ from MusicBrainz."""
    values = {"title": cand.title, "artist": cand.artist, "album": cand.album,
              "album_artist": cand.album_artist or cand.artist, "year": cand.year}
    proposed, previous = {}, {}
    blocked: set[str] = set()
    for k, v in values.items():
        if v in (None, ""):
            continue
        cur = getattr(q, k)
        if cur in (None, ""):
            proposed[k] = v
        elif k != "year" and _norm(cur) != _norm(v):
            # Only fix what is clearly the same thing written differently (case, punctuation, a typo).
            # A different title, another edition or another version marker is NOT a correction.
            # album: folder-style notes like "[Mastering] (1985) DSF" are junk, so compare the cleaned name
            base = clean_album(cur) or cur if k == "album" else cur
            if k == "album":
                same = _norm(base) == _norm(v)
            else:
                same = _similar(cur, v) >= 0.85 and _marks(cur) == _marks(v)
            if not same and (k != "album" or _similar(base, v) < 0.85):
                blocked.add(k)
            else:
                proposed[k] = v
                previous[k] = cur
    if blocked & {"title", "artist"}:
        return None  # probably another recording: suggest nothing rather than something wrong
    if q.year and cand.year and q.year != cand.year and q.album and "album" not in blocked:
        proposed["year"] = cand.year  # same album, so the year can be trusted
        previous["year"] = q.year
    if not proposed:
        return None
    return Suggestion(q, cand, proposed, accepted=cand.score >= CONFIDENT, previous=previous)


def build_suggestion(q: TrackQuery, cand: Candidate) -> Suggestion | None:
    values = {"title": cand.title, "artist": cand.artist, "album": cand.album,
              "album_artist": cand.album_artist or cand.artist, "year": cand.year}
    missing = set(q.missing())
    proposed = {k: v for k, v in values.items() if k in missing and v not in (None, "")}
    return Suggestion(q, cand, proposed) if proposed else None


def run_enrichment(queries: list[TrackQuery], mb: MusicBrainz, acoustid_key: str | None,
                   cancel: CancelToken, progress: Callable[[int, int], None] | None = None,
                   correct: bool = False) -> tuple[list[Suggestion], list[str]]:
    """Look every query up. Returns (suggestions, notes); network failures stop the run with a note."""
    out: list[Suggestion] = []
    notes: list[str] = []
    todo = [q for q in queries if needs_lookup(q, correct)]
    group_years: dict[str, int | None] = {}
    use_fp = bool(acoustid_key) and acoustid.find_fpcalc() is not None
    for n, q in enumerate(todo, 1):
        cancel.raise_if_cancelled()
        if progress:
            progress(n, len(todo))
        try:
            fp_cands: list[Candidate] = []
            if use_fp:
                try:
                    duration, fp = acoustid.fingerprint(q.path)
                    fp_cands = [c for c in acoustid.lookup(acoustid_key or "", duration, fp) if c.score >= 90]
                except LookupError_ as exc:
                    log.info("fingerprint lookup failed for %s: %s", q.path.name, exc)
            # By sound we learn WHO and WHAT the recording is; the album is then chosen the same careful way as
            # for text lookups (AcoustID lists every release, including compilations and reissues).
            heard = max(fp_cands, key=lambda c: c.score, default=None)
            title, artist = (heard.title, heard.artist) if heard else (q.title, q.artist)
            cands: list[Candidate] = []
            if title and artist:
                album = clean_album(q.album)
                cands = mb.search_recordings(title, artist, album) if album else []
                if not cands or min((c.year or 0) for c in cands) >= 2000:
                    # the album text (often a messy folder name) may not match, or only a recent reissue matched:
                    # search by artist and title too, so the original release can be found
                    cands = cands + mb.search_recordings(title, artist, None, limit=25)
            cands = cands or fp_cands
            if not cands:
                continue  # not enough information to search
            # a match confirmed by fingerprint needs no title/artist resemblance check against messy file names
            chosen = _pick(replace(q, title=None, artist=None) if heard else q, cands)
            if chosen and chosen.group_mbid:
                if chosen.group_mbid not in group_years:
                    group_years[chosen.group_mbid] = mb.first_release_year(chosen.group_mbid)
                first_year = group_years[chosen.group_mbid]
                if first_year and (chosen.year is None or first_year < chosen.year):
                    chosen = replace(chosen, year=first_year)
            sugg = (build_correction if correct else build_suggestion)(q, chosen) if chosen else None
            if sugg:
                out.append(sugg)
        except LookupError_ as exc:
            notes.append(str(exc))
            break  # offline or blocked: do not hammer the server
    return out, notes
