# PyInstaller spec: a folder build (fast start, fewer false alarms than one-file). Run from the repo root:
#   pyinstaller packaging/podbridge.spec --noconfirm
from pathlib import Path

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

a = Analysis(
    [str(ROOT / "packaging" / "podbridge_entry.py")],
    pathex=[str(SRC)],
    datas=[(str(SRC / "podbridge" / "localization" / "translations"), "podbridge/localization/translations")],
    # standard modules a user plugin is likely to want; the bundle only contains what the app itself imports
    hiddenimports=["json", "shutil", "urllib.request", "urllib.parse", "ssl", "csv", "re", "hashlib", "zipfile",
                   "sqlite3", "xml.etree.ElementTree", "html.parser"],
    excludes=["tkinter", "pytest", "mypy", "ruff"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PodBridge", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="PodBridge", upx=False)
