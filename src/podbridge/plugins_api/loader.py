"""Find and load user plugins from the ``plugins`` folder, only after the user trusts each file.

A plugin is a ``.py`` file that defines ``PROVIDERS = [SomeProviderClass, ...]`` (classes deriving from
BaseAlbumProvider with a no-argument constructor). Loading runs the file's code with the user's full
permissions, so each file's SHA-256 must be approved first; any change to the file requires approval again.
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
from dataclasses import dataclass
from pathlib import Path

from podbridge.core import paths
from podbridge.plugins_api.base import BaseAlbumProvider
from podbridge.settings.store import Settings

log = logging.getLogger(__name__)


def plugins_dir() -> Path:
    folder = paths.data_dir() / "plugins"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@dataclass(frozen=True)
class PluginStatus:
    path: Path
    sha256: str
    trusted: bool  # approved by the user for exactly this content


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover(settings: Settings, folder: Path | None = None) -> list[PluginStatus]:
    trusted = settings.get("trusted_plugins") or {}
    out = []
    for p in sorted((folder or plugins_dir()).glob("*.py")):
        digest = _sha(p)
        out.append(PluginStatus(p, digest, trusted.get(p.name) == digest))
    return out


def trust(settings: Settings, status: PluginStatus) -> None:
    trusted = dict(settings.get("trusted_plugins") or {})
    trusted[status.path.name] = status.sha256
    settings.set("trusted_plugins", trusted)


def revoke(settings: Settings, name: str) -> None:
    trusted = dict(settings.get("trusted_plugins") or {})
    trusted.pop(name, None)
    settings.set("trusted_plugins", trusted)


def load_trusted(settings: Settings, folder: Path | None = None) -> tuple[list[BaseAlbumProvider], list[str]]:
    """Instantiate the providers of every trusted plugin. Returns (providers, problems)."""
    providers: list[BaseAlbumProvider] = []
    problems: list[str] = []
    for st in discover(settings, folder):
        if not st.trusted:
            continue
        try:
            if _sha(st.path) != st.sha256:  # changed between listing and loading
                raise RuntimeError("file changed after it was approved")
            spec = importlib.util.spec_from_file_location(f"podbridge_plugin_{st.path.stem}", st.path)
            module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
            spec.loader.exec_module(module)  # type: ignore[union-attr]
            for cls in getattr(module, "PROVIDERS", []):
                if not (isinstance(cls, type) and issubclass(cls, BaseAlbumProvider)):
                    raise TypeError(f"{cls!r} is not a BaseAlbumProvider")
                providers.append(cls())
        except Exception as exc:  # a broken plugin must not break PodBridge
            log.warning("plugin %s failed: %s", st.path.name, exc, exc_info=True)
            problems.append(f"{st.path.name}: {exc}")
    return providers, problems
