"""
Detects browser downloads in the user's Downloads folder — no browser
extension needed.

Chrome / Edge / Brave / Opera write ``name.ext.crdownload`` (first as
``Unconfirmed 12345.crdownload``) and rename it when done; Firefox writes
``name.ext.part`` next to a 0-byte ``name.ext``. Polling the folder once a
second (``os.scandir`` — sizes come free with the directory listing on
Windows) is enough to show live progress and a "download complete" event.
"""

from __future__ import annotations

import ctypes
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

TEMP_SUFFIXES = (".crdownload", ".part", ".partial", ".opdownload")
STALE_TEMP_SECONDS = 120.0     # temp files untouched this long are abandoned
NEW_FILE_WINDOW = 15.0         # a new finished file must be this fresh


@dataclass
class ActiveDownload:
    temp_path: str
    size: int
    started: float
    speed: float = 0.0            # bytes / second (smoothed)
    _last_size: int = 0
    _last_t: float = 0.0

    @property
    def display_name(self) -> str:
        base = os.path.basename(self.temp_path)
        for suf in TEMP_SUFFIXES:
            if base.lower().endswith(suf):
                base = base[: -len(suf)]
                break
        if base.lower().startswith("unconfirmed "):
            return "Preparing download…"
        return base


@dataclass
class DownloadEvent:
    kind: str                     # "started" | "completed" | "cancelled"
    name: str
    path: str = ""
    size: int = 0


def _is_temp(name: str) -> bool:
    return name.lower().endswith(TEMP_SUFFIXES)


def _strip_temp(path: str) -> str:
    low = path.lower()
    for suf in TEMP_SUFFIXES:
        if low.endswith(suf):
            return path[: -len(suf)]
    return path


def downloads_folder() -> str:
    """The real Downloads folder (honours a moved/redirected folder)."""
    try:
        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]
        # FOLDERID_Downloads {374DE290-123F-4565-9164-39C4925E467B}
        fid = GUID(0x374DE290, 0x123F, 0x4565,
                   (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
        out = ctypes.c_wchar_p()
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ole32.CoTaskMemFree(out)
            if path and os.path.isdir(path):
                return path
    except (AttributeError, OSError):
        pass
    return str(Path.home() / "Downloads")


class DownloadTracker:
    """Call ``poll()`` about once a second; returns new ``DownloadEvent``s."""

    def __init__(self, folder: Optional[str] = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.folder = folder or downloads_folder()
        self._clock = clock
        self._wall = wall
        self.active: Dict[str, ActiveDownload] = {}
        self._known_files: Optional[set] = None
        self._ignored: set = set()

    def poll(self) -> List[DownloadEvent]:
        now, wall_now = self._clock(), self._wall()
        temps: Dict[str, int] = {}
        files: Dict[str, tuple] = {}
        try:
            with os.scandir(self.folder) as it:
                for e in it:
                    try:
                        if not e.is_file():
                            continue
                        st = e.stat()
                    except OSError:
                        continue
                    if _is_temp(e.name):
                        if wall_now - st.st_mtime > STALE_TEMP_SECONDS:
                            continue           # abandoned partial download
                        temps[e.path] = st.st_size
                    else:
                        files[e.path] = (st.st_size, st.st_mtime)
        except OSError:
            return []

        events: List[DownloadEvent] = []
        first_scan = self._known_files is None
        if first_scan:
            # Don't announce downloads that were already running at startup
            # as "started", but do track them.
            self._known_files = set(files)

        # Temps that vanished: completed (final file exists) or cancelled
        vanished = [p for p in self.active if p not in temps]
        appeared = [p for p in temps if p not in self.active and p not in self._ignored]

        for p in vanished:
            dl = self.active.pop(p)
            final = _strip_temp(p)
            if final in files and files[final][0] > 0:
                events.append(DownloadEvent("completed", os.path.basename(final), final, files[final][0]))
            elif appeared:
                # Chrome renamed "Unconfirmed N.crdownload" → "name.crdownload"
                nxt = appeared.pop(0)
                # Keep the previous sample so speed carries across the rename
                self.active[nxt] = ActiveDownload(nxt, temps[nxt], dl.started, dl.speed,
                                                  dl._last_size, dl._last_t)
            else:
                events.append(DownloadEvent("cancelled", dl.display_name))

        for p in appeared:
            self.active[p] = ActiveDownload(p, temps[p], now, 0.0, temps[p], now)
            if not first_scan:
                events.append(DownloadEvent("started", self.active[p].display_name, p, temps[p]))

        # Progress + smoothed speed
        for p, dl in self.active.items():
            size = temps.get(p, dl.size)
            dt = now - dl._last_t
            if dt > 0.2:
                inst = max(0.0, (size - dl._last_size) / dt)
                dl.speed = inst if dl.speed == 0.0 else dl.speed * 0.6 + inst * 0.4
                dl._last_size, dl._last_t = size, now
            dl.size = size

        # Small downloads that finished between polls (temp never seen)
        completed_paths = {e.path for e in events if e.kind == "completed"}
        for p, (size, mtime) in files.items():
            if p in self._known_files or p in completed_paths:
                continue
            name = os.path.basename(p)
            if size <= 0 or name.startswith(("~$", ".")) or name.lower() == "desktop.ini":
                continue
            if any(t.lower().startswith(p.lower()) for t in temps):
                continue   # Firefox placeholder next to its .part
            if wall_now - mtime <= NEW_FILE_WINDOW:
                events.append(DownloadEvent("completed", name, p, size))
        self._known_files = set(files)
        return events


def format_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"
