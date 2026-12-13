"""Structured-ish logging: rotating file + console. No telemetry, logs stay local."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s [%(threadName)s] %(message)s"
_configured = False


def setup_logging(log_directory: Path, level: int = logging.INFO, console: bool = True) -> Path:
    """Configure root logging once. Returns the log file path."""
    global _configured
    log_file = log_directory / "podbridge.log"
    if _configured:
        return log_file
    root = logging.getLogger()
    root.setLevel(level)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(file_handler)
    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(stream)
    _configured = True
    return log_file
