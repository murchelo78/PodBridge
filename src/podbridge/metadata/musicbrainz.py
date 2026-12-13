"""Minimal MusicBrainz + Cover Art Archive client (standard library only).

* Runs only when the user starts it; nothing is sent in the background.
* Identifies itself with a User-Agent and keeps to MusicBrainz's limit of one request per second.
* ``opener`` can be replaced in tests; the default talks HTTPS to musicbrainz.org / coverartarchive.org.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from podbridge import __version__

log = logging.getLogger(__name__)

MB_ROOT = "https://musicbrainz.org/ws/2/"
CAA_ROOT = "https://coverartarchive.org/"
USER_AGENT = f"PodBridge/{__version__} (desktop app for classic iPods)"


class LookupError_(RuntimeError):
    """Network or API failure (message is safe to show to the user)."""


@dataclass(frozen=True)
class Candidate:
    title: str
    artist: str
    album: str | None
    album_artist: str | None
    year: int | None
    track_no: int | None
    score: int  # 0-100 as reported by MusicBrainz / AcoustID
    recording_mbid: str | None
    release_mbid: str | None
    source: str  # "musicbrainz" | "acoustid"
    group_mbid: str | None = None  # release group: the album as a work, independent of reissues
    rank: int = 0  # lower = more likely the original studio album (official, Album, not live/compilation)


def _credit(parts: list[dict] | None) -> str:
    return "".join((p.get("name") or p.get("artist", {}).get("name", "")) + (p.get("joinphrase") or "")
                   for p in parts or []).strip()


def _year(date: str | None) -> int | None:
    try:
        return int((date or "")[:4])
    except ValueError:
        return None


def _lucene(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class MusicBrainz:
    def __init__(self, opener: Callable[[urllib.request.Request], object] | None = None,
                 min_interval: float = 1.1, sleep: Callable[[float], None] = time.sleep,
                 contact: str | None = None) -> None:
        # MusicBrainz asks for a User-Agent with contact info and throttles anonymous ones (503) much harder.
        contact = (contact or "").strip()
        self._ua = f"PodBridge/{__version__} ( {contact} )" if contact else USER_AGENT
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=20))  # noqa: S310
        self._interval = min_interval
        self._sleep = sleep
        self._last = 0.0

    def _get(self, url: str) -> bytes:
        wait = self._interval - (time.monotonic() - self._last)
        if wait > 0:
            self._sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": self._ua, "Accept": "application/json"})
        for attempt in range(4):
            try:
                with self._open(req) as resp:  # type: ignore[attr-defined]
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    raise FileNotFoundError(url) from exc
                if exc.code in (429, 503) and attempt < 3:  # rate limited: wait as the server asks, then retry
                    try:
                        delay = float(exc.headers.get("Retry-After")) if exc.headers else 0.0
                    except (TypeError, ValueError):
                        delay = 0.0
                    self._sleep(min(max(delay, 3.0 * (attempt + 1)), 20.0))
                    self._last = time.monotonic()
                    continue
                raise LookupError_(f"HTTP {exc.code} from {urllib.parse.urlparse(url).netloc}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise LookupError_(f"cannot reach {urllib.parse.urlparse(url).netloc}: {exc}") from exc
        raise LookupError_("too many retries")

    def search_recordings(self, title: str, artist: str | None = None, album: str | None = None,
                          limit: int = 25) -> list[Candidate]:
        query = f"recording:{_lucene(title)}"
        if artist:
            query += f" AND artist:{_lucene(artist)}"
        if album:
            query += f" AND release:{_lucene(album)}"
        url = MB_ROOT + "recording?" + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": limit})
        try:
            data = json.loads(self._get(url))
        except ValueError as exc:
            raise LookupError_("unexpected answer from MusicBrainz") from exc
        return parse_recordings(data)

    def first_release_year(self, group_mbid: str) -> int | None:
        """Year the album first came out (its release group), so a 2025 reissue does not hide the 1985 original."""
        try:
            data = json.loads(self._get(f"{MB_ROOT}release-group/{urllib.parse.quote(group_mbid)}?fmt=json"))
        except (FileNotFoundError, ValueError):
            return None
        return _year(data.get("first-release-date"))

    def search_releases(self, album: str, artist: str | None = None, limit: int = 10) -> list[tuple[str, int]]:
        """(release MBID, rank) of releases called ``album`` (by ``artist``), best first: official albums, earliest."""
        query = f"release:{_lucene(album)}"
        if artist:
            query += f" AND artist:{_lucene(artist)}"
        url = MB_ROOT + "release?" + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": limit})
        try:
            data = json.loads(self._get(url))
        except ValueError as exc:
            raise LookupError_("unexpected answer from MusicBrainz") from exc
        ranked = []
        for rel in data.get("releases", []):
            if not rel.get("id") or int(rel.get("score", 0)) < 90:
                continue
            group = rel.get("release-group") or {}
            penalty = (0 if rel.get("status") == "Official" else 2) + (0 if group.get("primary-type") == "Album" else 1) \
                + (1 if group.get("secondary-types") else 0)
            ranked.append((penalty, _year(rel.get("date")) or 9999, rel["id"]))
        ranked.sort()
        return [(rid, penalty) for penalty, _y, rid in ranked]

    def front_cover(self, release_mbid: str, size: int = 500) -> bytes | None:
        try:
            return self._get(f"{CAA_ROOT}release/{urllib.parse.quote(release_mbid)}/front-{size}")
        except FileNotFoundError:
            return None


def parse_recordings(data: dict) -> list[Candidate]:
    out: list[Candidate] = []
    for rec in data.get("recordings", []):
        releases = rec.get("releases") or []
        # Prefer an official album release over singles/compilations/bootlegs.
        def rank(rel: dict) -> int:
            group = rel.get("release-group") or {}
            return ((0 if rel.get("status") == "Official" else 2) + (0 if group.get("primary-type") == "Album" else 1)
                    + (4 if group.get("secondary-types") else 0))
        rel = sorted(releases, key=lambda r: (rank(r), r.get("date") or "9999"))[0] if releases else {}
        track_no = None
        for medium in rel.get("media") or []:
            for trk in medium.get("track") or []:
                try:
                    track_no = int(trk.get("number"))
                except (TypeError, ValueError):
                    pass
                break
            break
        out.append(Candidate(
            title=rec.get("title") or "", artist=_credit(rec.get("artist-credit")),
            album=rel.get("title"), album_artist=_credit(rel.get("artist-credit")) or None,
            year=_year(rel.get("date")), track_no=track_no, score=int(rec.get("score") or 0),
            recording_mbid=rec.get("id"), release_mbid=rel.get("id"), source="musicbrainz",
            rank=rank(rel) if rel else 9, group_mbid=(rel.get("release-group") or {}).get("id")))
    return [c for c in out if c.title and c.artist]
