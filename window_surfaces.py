"""
Window ledges for pets to stand on.

Scans the visible top-level windows (front to back) and returns the parts of
each window's top edge that are actually visible — i.e. not hidden behind a
window in front of it — as ``Surface`` segments in Qt logical coordinates.

Pure Win32 via ctypes, cached for a short time so many pets can share it.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class Surface:
    hwnd: int
    win_left: float   # window's left edge (tracks window movement)
    top: float        # y of the window's top edge
    left: float       # visible segment start
    right: float      # visible segment end


# ── Win32 setup (private DLL handles so argtypes don't leak to other libs) ────

try:
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwm = ctypes.WinDLL("dwmapi")
except (AttributeError, OSError):  # non-Windows
    _u32 = _dwm = None

_EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM) if _u32 else None

if _u32:
    _u32.EnumWindows.argtypes = [_EnumProc, wt.LPARAM]
    _u32.IsWindowVisible.argtypes = [wt.HWND]
    _u32.IsIconic.argtypes = [wt.HWND]
    _u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _u32.GetWindowTextLengthW.argtypes = [wt.HWND]
    _u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    _u32.GetWindowLongW.restype = ctypes.c_long
    _u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

# Desktop / shell windows that are never ledges (taskbar is the floor already)
_SHELL_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
}

MIN_SEGMENT_NATIVE = 60   # ignore visible slivers narrower than this


def _window_rect(hwnd) -> Optional[Tuple[int, int, int, int]]:
    """Visible frame (without the invisible resize shadow) in physical px."""
    r = wt.RECT()
    if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                  ctypes.byref(r), ctypes.sizeof(r)) != 0:
        if not _u32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    if r.right - r.left <= 0 or r.bottom - r.top <= 0:
        return None
    return r.left, r.top, r.right, r.bottom


def _is_cloaked(hwnd) -> bool:
    cloaked = wt.DWORD(0)
    _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return cloaked.value != 0


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    _u32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def subtract_intervals(lo: float, hi: float, cuts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """[lo, hi] minus the union of ``cuts`` → list of remaining intervals."""
    segs = [(lo, hi)]
    for c_lo, c_hi in cuts:
        nxt = []
        for s_lo, s_hi in segs:
            if c_hi <= s_lo or c_lo >= s_hi:
                nxt.append((s_lo, s_hi))
                continue
            if c_lo > s_lo:
                nxt.append((s_lo, c_lo))
            if c_hi < s_hi:
                nxt.append((c_hi, s_hi))
        segs = nxt
    return segs


def visible_top_edges(windows: List[Tuple[int, Tuple[int, int, int, int], bool]]):
    """Given windows front-to-back as (hwnd, rect, can_be_surface), return
    (hwnd, left, top, seg_left, seg_right) for every visible top-edge piece."""
    out = []
    above: List[Tuple[int, int, int, int]] = []
    for hwnd, (l, t, r, b), can_be_surface in windows:
        if can_be_surface:
            cuts = [(ol, orr) for (ol, ot, orr, ob) in above if ot <= t < ob]
            for s_lo, s_hi in subtract_intervals(l, r, cuts):
                if s_hi - s_lo >= MIN_SEGMENT_NATIVE:
                    out.append((hwnd, l, t, s_lo, s_hi))
        above.append((l, t, r, b))
    return out


def _enum_windows():
    """Front-to-back list of (hwnd, rect, can_be_surface) for visible windows."""
    my_pid = os.getpid()
    result = []

    def cb(hwnd, _):
        try:
            if not _u32.IsWindowVisible(hwnd) or _u32.IsIconic(hwnd) or _is_cloaked(hwnd):
                return True
            pid = wt.DWORD()
            _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:          # our own pets / island
                return True
            cls = _class_name(hwnd)
            if cls in _SHELL_CLASSES:
                return True
            rect = _window_rect(hwnd)
            if rect is None:
                return True
            ex = _u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            titled = _u32.GetWindowTextLengthW(hwnd) > 0
            can_be_surface = titled and not (ex & WS_EX_TOOLWINDOW) and (rect[2] - rect[0]) >= 200
            result.append((int(hwnd or 0), rect, can_be_surface))
        except OSError:
            pass
        return True

    _u32.EnumWindows(_EnumProc(cb), 0)
    return result


# ── Native (physical px) → Qt logical coordinates ────────────────────────────

def _to_logical(x: float, y: float) -> Tuple[float, float]:
    """Qt6 keeps each screen's origin in native px and scales sizes by DPR."""
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            return x, y
        for sc in app.screens():
            g = sc.geometry()
            dpr = sc.devicePixelRatio() or 1.0
            ox, oy = g.x(), g.y()
            if ox <= x < ox + g.width() * dpr and oy <= y < oy + g.height() * dpr:
                return ox + (x - ox) / dpr, oy + (y - oy) / dpr
        sc = app.primaryScreen()
        if sc:
            dpr = sc.devicePixelRatio() or 1.0
            g = sc.geometry()
            return g.x() + (x - g.x()) / dpr, g.y() + (y - g.y()) / dpr
    except Exception:
        pass
    return x, y


class WindowSurfaceProvider:
    """Callable returning current ``Surface`` list, cached for ``ttl`` seconds."""

    def __init__(self, ttl: float = 0.1):
        self._ttl = ttl
        self._stamp = -1.0
        self._cache: List[Surface] = []

    def __call__(self) -> List[Surface]:
        now = time.monotonic()
        if now - self._stamp >= self._ttl:
            self._stamp = now
            self._cache = self._scan()
        return self._cache

    @staticmethod
    def _scan() -> List[Surface]:
        if _u32 is None:
            return []
        out = []
        for hwnd, wl, wt_, sl, sr in visible_top_edges(_enum_windows()):
            lx, ly = _to_logical(wl, wt_)
            sl_x, _ = _to_logical(sl, wt_)
            sr_x, _ = _to_logical(sr - 1, wt_)
            out.append(Surface(hwnd, lx, ly, sl_x, sr_x + 1))
        return out


_shared: Optional[WindowSurfaceProvider] = None


def shared_provider() -> WindowSurfaceProvider:
    global _shared
    if _shared is None:
        _shared = WindowSurfaceProvider()
    return _shared
