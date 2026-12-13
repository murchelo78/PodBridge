"""Minimal JSON-based translation layer. UI code only ever calls ``tr("key")``."""

from __future__ import annotations

import json
import locale
import logging
from pathlib import Path

log = logging.getLogger(__name__)

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "pl": "Polski",
    "uk": "Українська",
    "ru": "Русский",
}
_DIR = Path(__file__).parent / "translations"
_FALLBACK = "en"


def _load(code: str) -> dict[str, str]:
    path = _DIR / f"{code}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.exception("Could not load translations for %s", code)
        return {}


def detect_system_language() -> str:
    try:
        code = (locale.getlocale()[0] or "").split("_")[0].lower()
    except ValueError:
        code = ""
    return code if code in SUPPORTED_LANGUAGES else _FALLBACK


class Translator:
    def __init__(self, language: str | None = None) -> None:
        self._fallback = _load(_FALLBACK)
        self.language = _FALLBACK
        self._table: dict[str, str] = self._fallback
        self.set_language(language)

    def set_language(self, language: str | None) -> None:
        code = language if language in SUPPORTED_LANGUAGES else detect_system_language()
        self.language = code
        self._table = self._fallback if code == _FALLBACK else _load(code)

    def tr(self, key: str, **kwargs: object) -> str:
        text = self._table.get(key) or self._fallback.get(key)
        if text is None:
            log.warning("Missing translation key: %s", key)
            return key
        try:
            return text.format(**kwargs) if kwargs else text
        except (KeyError, IndexError):
            log.warning("Bad format arguments for translation key: %s", key)
            return text


_translator = Translator()


def set_language(language: str | None) -> None:
    _translator.set_language(language)


def current_language() -> str:
    return _translator.language


def tr(key: str, **kwargs: object) -> str:
    return _translator.tr(key, **kwargs)
