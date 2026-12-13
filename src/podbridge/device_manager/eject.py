"""Safe eject. EXPERIMENTAL: the Windows path has not been run on real hardware yet.

Windows: flush -> lock volume -> dismount -> allow removal -> eject media (falls back to the
Shell 'Eject' verb when the volume cannot be opened directly).  Other platforms use the
standard tools (diskutil / udisksctl).  Failures are reported honestly; "busy" means another
program has files open on the iPod, so unplugging now could lose data.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EjectResult:
    ok: bool
    reason: str  # ok | busy | simulated | error
    detail: str = ""


def _eject_windows(mount: Path) -> EjectResult:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                    wintypes.LPVOID]
    k32.DeviceIoControl.restype = wintypes.BOOL
    k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    letter = str(mount.anchor).rstrip("\\")  # "E:"
    invalid = ctypes.c_void_p(-1).value
    handle = k32.CreateFileW(f"\\\\.\\{letter}", 0xC0000000, 0x3, None, 3, 0, None)  # R/W, share R/W
    if handle in (None, invalid):
        err = ctypes.get_last_error()
        log.warning("Cannot open volume %s directly (error %s); using the Shell eject verb", letter, err)
        return _eject_windows_shell(letter)
    returned = wintypes.DWORD(0)
    try:
        k32.FlushFileBuffers(handle)
        locked = False
        for _ in range(5):  # other programs may hold the volume for a moment
            if k32.DeviceIoControl(handle, 0x00090018, None, 0, None, 0, ctypes.byref(returned), None):
                locked = True
                break
            import time
            time.sleep(0.5)
        if not locked:
            return EjectResult(False, "busy", "the volume is in use by another program")
        k32.DeviceIoControl(handle, 0x00090020, None, 0, None, 0, ctypes.byref(returned), None)  # dismount
        allow = ctypes.c_ubyte(0)  # PREVENT_MEDIA_REMOVAL { PreventMediaRemoval = FALSE }
        k32.DeviceIoControl(handle, 0x002D4804, ctypes.byref(allow), 1, None, 0, ctypes.byref(returned), None)
        if not k32.DeviceIoControl(handle, 0x002D4808, None, 0, None, 0, ctypes.byref(returned), None):
            return EjectResult(False, "error", f"eject request failed (error {ctypes.get_last_error()})")
        return EjectResult(True, "ok")
    finally:
        k32.CloseHandle(handle)


def _eject_windows_shell(letter: str) -> EjectResult:
    script = (f"$d=(New-Object -ComObject Shell.Application).NameSpace(17).ParseName('{letter}');"
              "if($d){$d.InvokeVerb('Eject')}else{exit 3}")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return EjectResult(False, "error", str(exc))
    if proc.returncode != 0:
        return EjectResult(False, "error", (proc.stderr or "shell eject failed").strip()[:200])
    return EjectResult(True, "ok", "requested through Windows Shell")


def _eject_posix(mount: Path) -> EjectResult:
    try:
        os.sync()
    except AttributeError:
        pass
    if sys.platform == "darwin":
        cmd = ["diskutil", "eject", str(mount)]
    else:
        source = None
        for line in Path("/proc/mounts").read_text().splitlines():
            parts = line.split()
            if len(parts) > 1 and parts[1].replace("\\040", " ") == str(mount):
                source = parts[0]
        if source is None:
            return EjectResult(False, "error", "mount point not found")
        cmd = ["udisksctl", "unmount", "-b", source]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return EjectResult(False, "error", str(exc))
    if proc.returncode != 0:
        text = (proc.stderr or proc.stdout).strip()
        busy = "busy" in text.lower()
        return EjectResult(False, "busy" if busy else "error", text[:200])
    return EjectResult(True, "ok")


def eject_device(device: DeviceInfo) -> EjectResult:
    if device.simulated:
        return EjectResult(False, "simulated")
    try:
        if sys.platform == "win32":
            return _eject_windows(device.mount_point)
        return _eject_posix(device.mount_point)
    except Exception as exc:
        log.exception("eject failed")
        return EjectResult(False, "error", f"{type(exc).__name__}: {exc}")
