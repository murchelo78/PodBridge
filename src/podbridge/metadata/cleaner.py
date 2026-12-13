"""Conservative tag clean-up: removes ripper/scene junk, never invents information.

Rules (deliberately narrow so legitimate titles are left alone):
* bracketed groups containing only known junk words are dropped ([FLAC 24-bit], (WEB), [320kbps]);
* ``www.something.tld`` fragments are dropped;
* underscores become spaces when the text has no spaces;
* titles that are entirely lower- or UPPER-case and have 2+ words get Title Case
  (single words are kept: they may be acronyms such as ABBA).
"""

from __future__ import annotations

import re

_JUNK_WORDS = (
    r"flac|mp3|aac|alac|ogg|wav|ape|lossless|lossy|web|cd|cdda|vinyl|vbr|cbr|hi-?res|hd|"
    r"\d+\s?-?\s?bit|\d+(?:\.\d+)?\s?k?hz|\d+\s?k(?:bps|bit/s)?|v[0-2]|rip|ripped|scene|"
    r"www\.[^\s\])]+|[a-z0-9-]+\.(?:com|net|org|ru|pl|info|to|me)"
)
_BRACKET = re.compile(
    rf"\s*[\[\(]\s*(?:(?:{_JUNK_WORDS})(?:[\s,/+-]+(?:{_JUNK_WORDS}))*)\s*[\]\)]", re.IGNORECASE
)
_URL = re.compile(r"\s*(?:https?://)?www\.[^\s]+", re.IGNORECASE)
_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "vs."}


def _title_case(text: str) -> str:
    words = text.split(" ")
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        out.append(lw if (i and lw in _SMALL) else lw[:1].upper() + lw[1:])
    return " ".join(out)


def clean_text(text: str | None, *, fix_case: bool = True) -> str | None:
    if text is None:
        return None
    original = text
    text = _BRACKET.sub("", text)
    text = _URL.sub("", text)
    if "_" in text and " " not in text.strip():
        text = text.replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip(" -_. ")
    if not text:
        return original.strip() or None  # never turn a value into nothing
    letters = [c for c in text if c.isalpha()]
    if fix_case and len(text.split()) >= 2 and letters and (
        all(c.islower() for c in letters) or all(c.isupper() for c in letters)
    ):
        text = _title_case(text)
    return text
