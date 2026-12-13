"""AcoustID lookup through Chromaprint's ``fpcalc`` (optional: needs fpcalc and a free AcoustID key)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from podbridge.core import paths
from podbridge.metadata.musicbrainz import USER_AGENT, Candidate, LookupError_, _credit, _year

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
API = "https://api.acoustid.org/v2/lookup"


def find_fpcalc() -> str | None:
    found = shutil.which("fpcalc")
    if found:
        return found
    exe = "fpcalc.exe" if sys.platform == "win32" else "fpcalc"
    for folder in (paths.data_dir() / "chromaprint", paths.data_dir() / "ffmpeg"):
        if (folder / exe).is_file():
            return str(folder / exe)
    return None


def fingerprint(path: Path, timeout: float = 60) -> tuple[int, str]:
    tool = find_fpcalc()
    if tool is None:
        raise LookupError_("fpcalc (Chromaprint) not found")
    proc = subprocess.run([tool, "-json", str(path)], capture_output=True, text=True, timeout=timeout,
                          creationflags=_NO_WINDOW, check=False)
    if proc.returncode != 0:
        raise LookupError_(f"fpcalc failed: {(proc.stderr or '').strip()[:120]}")
    data = json.loads(proc.stdout)
    return int(data["duration"]), str(data["fingerprint"])


def lookup(client_key: str, duration: int, fp: str, opener=None) -> list[Candidate]:
    """POST the fingerprint (long fingerprints do not belong in a URL). API errors are reported with AcoustID's own message."""
    body = urllib.parse.urlencode({"client": client_key, "duration": duration, "fingerprint": fp,
                                   "meta": "recordings+releases", "format": "json"}, safe="+").encode("ascii")
    req = urllib.request.Request(API, data=body, headers={"User-Agent": USER_AGENT,
                                                          "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with (opener or (lambda r: urllib.request.urlopen(r, timeout=20)))(req) as resp:  # noqa: S310
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        message = ""
        try:
            message = (json.loads(exc.read()).get("error") or {}).get("message", "")
        except (ValueError, OSError, AttributeError):
            pass
        raise LookupError_(f"AcoustID HTTP {exc.code}: {message or exc.reason} (is this an application key from "
                           f"acoustid.org/my-applications, not a user key?)") from exc
    except (OSError, ValueError) as exc:
        raise LookupError_(f"AcoustID: {exc}") from exc
    return parse_lookup(data)


def parse_lookup(data: dict) -> list[Candidate]:
    if data.get("status") != "ok":
        raise LookupError_(f"AcoustID error: {(data.get('error') or {}).get('message', 'unknown')}")
    out: list[Candidate] = []
    for result in data.get("results", []):
        score = int(round(float(result.get("score", 0)) * 100))
        for rec in result.get("recordings", []):
            releases = rec.get("releases") or []
            rel = releases[0] if releases else {}
            artist = _credit([{"name": a.get("name"), "joinphrase": a.get("joinphrase", "")} for a in rec.get("artists", [])])
            if rec.get("title") and artist:
                date = rel.get("date") or {}
                year = date.get("year") if isinstance(date, dict) else _year(str(date))
                out.append(Candidate(rec["title"], artist, rel.get("title"), None,
                                     int(year) if year else None, None, score, rec.get("id"), rel.get("id"), "acoustid"))
    return sorted(out, key=lambda c: -c.score)
