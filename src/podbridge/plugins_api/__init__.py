"""Album source plugins: a small interface plus a loader that asks before running anyone's code."""

from podbridge.plugins_api.base import AlbumInfo, BaseAlbumProvider
from podbridge.plugins_api.sources import Hit, build_providers, fetch, search_all
from podbridge.plugins_api.loader import PluginStatus, discover, load_trusted, plugins_dir, trust

__all__ = ["Hit", "build_providers", "fetch", "search_all", "AlbumInfo", "BaseAlbumProvider", "PluginStatus", "discover", "load_trusted", "plugins_dir", "trust"]
