"""
Live wallpaper for PixelPet: videos, GIFs or animated scenes playing behind
the desktop icons.

  • Videos and GIFs (mp4, webm, mkv, mov, avi, wmv, m4v, gif) play through Qt
    Multimedia (hardware decoding where available). Frames are converted on
    a worker thread, so the pets and the Island stay smooth.
  • Six built-in animated scenes (aurora, nebula, synthwave, bokeh, starfield,
    ocean) are GPU shaders drawn at reduced size and scaled up, so they need
    no files and little CPU.
  • Pauses by itself while a maximized or full-screen window hides the
    desktop (per monitor) and, if you like, while the laptop runs on battery.
  • The other videos in the same folder form a playlist: Next, shuffle, and
    change every N minutes.
  • Big videos (4K, 60 fps, very high bitrate) stutter because every frame
    must be converted and shrunk. The first time one is chosen, ffmpeg makes
    a copy sized to the screen at 30 fps in the background (original file
    untouched); the copy plays from then on.
  • One wallpaper per monitor (or only the primary one), with fill / fit /
    stretch, speed, sound and volume.
  • "Use Current Frame as Wallpaper" saves the frame on screen as the normal
    Windows wallpaper.

How it gets behind the icons: Explorer is asked (message 0x052C) to split the
wallpaper from the icon layer, then our window becomes a child of that layer.
On Windows 11 24H2 and later the icons live inside Progman, so the window goes
into Progman right under the icon view; on older builds it goes into the
WorkerW window behind the icons. If Explorer restarts, the window is put back
within a couple of seconds.

On 24H2 a window inside Progman must be "layered", and layered windows don't
show GPU swap chains (they stay black). So every wallpaper window paints
plain images: the GPU still renders the scenes and decodes the video, and
only the finished frame is painted.

Settings are in live_wallpaper_store.py (shared with JARVIS).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import hashlib
import json
import random
import shutil
import subprocess
import threading
import time
from array import array
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QActionGroup, QDesktopServices, QGuiApplication, QImage,
                           QPainter, QVector2D)
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QWidget

import live_wallpaper_store as store

# ── Win32 ────────────────────────────────────────────────────────────────────

try:
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _dwmapi = ctypes.windll.dwmapi
    _gdi32 = ctypes.windll.gdi32
except Exception:              # not Windows: the module loads but does nothing
    _user32 = _kernel32 = _dwmapi = _gdi32 = None

if _user32 is not None:
    _user32.FindWindowW.restype = wt.HWND
    _user32.FindWindowExW.restype = wt.HWND
    _user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetParent.restype = wt.HWND
    _user32.SetParent.argtypes = [wt.HWND, wt.HWND]
    _user32.GetParent.restype = wt.HWND
    _user32.GetParent.argtypes = [wt.HWND]
    _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT,
                                            wt.UINT, ctypes.POINTER(ctypes.c_size_t)]
    _user32.MonitorFromWindow.restype = wt.HMONITOR
    _user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    _user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.c_void_p]
    _user32.IsWindow.argtypes = [wt.HWND]
    _user32.IsWindowVisible.argtypes = [wt.HWND]
    _user32.IsIconic.argtypes = [wt.HWND]
    _user32.IsZoomed.argtypes = [wt.HWND]
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _user32.MapWindowPoints.argtypes = [wt.HWND, wt.HWND, ctypes.POINTER(wt.RECT), wt.UINT]
    _user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ctypes.c_ubyte, wt.DWORD]
    _user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
    _user32.GetDC.restype = wt.HDC
    _user32.GetDC.argtypes = [wt.HWND]
    _user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    _user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _gdi32.SetDIBitsToDevice.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD, wt.DWORD,
                                         ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT,
                                         ctypes.c_void_p, ctypes.c_void_p, wt.UINT]

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_POPUP, WS_CAPTION, WS_THICKFRAME = 0x40000000, 0x80000000, 0x00C00000, 0x00040000
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x80000, 0x08000000
HWND_TOP, HWND_BOTTOM = 0, 1
SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_FRAMECHANGED = 0x0010, 0x0040, 0x0020
MONITOR_DEFAULTTONULL = 0
_SHELL_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")

_ENUM_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_MON_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(64)
    _user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _desktop_host() -> Optional[Tuple[int, int, bool]]:
    """(parent window, window to sit under, needs WS_EX_LAYERED) for the wallpaper layer."""
    if _user32 is None:
        return None
    prog = _user32.FindWindowW("Progman", None)
    if not prog:
        return None
    res = ctypes.c_size_t()
    # ask Explorer to create the WorkerW wallpaper layer (what every live-wallpaper app does)
    _user32.SendMessageTimeoutW(prog, 0x052C, 0xD, 0x1, 0, 1000, ctypes.byref(res))
    _user32.SendMessageTimeoutW(prog, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))

    defview = _user32.FindWindowExW(prog, None, "SHELLDLL_DefView", None)
    if defview:
        # Windows 11 24H2+: icons are inside Progman; go right under the icon view.
        return int(prog), int(defview), True

    found = [None]

    def cb(hwnd, _):
        if _user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            found[0] = _user32.FindWindowExW(None, hwnd, "WorkerW", None)
            return False
        return True

    _user32.EnumWindows(_ENUM_PROC(cb), 0)
    if found[0]:
        return int(found[0]), HWND_TOP, False
    return int(prog), HWND_BOTTOM, False


def _monitors() -> List[Tuple[int, Tuple[int, int, int, int], bool]]:
    """[(hmonitor, (left, top, right, bottom) in physical pixels, is_primary)]"""
    out = []
    if _user32 is None:
        return out

    def cb(hmon, _hdc, _rect, _):
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out.append((int(hmon), (r.left, r.top, r.right, r.bottom), bool(mi.dwFlags & 1)))
        return True

    _user32.EnumDisplayMonitors(None, None, _MON_PROC(cb), 0)
    out.sort(key=lambda m: (not m[2], m[1][0], m[1][1]))     # primary first
    return out


def _is_cloaked(hwnd) -> bool:
    if _dwmapi is None:
        return False
    val = ctypes.c_int(0)
    _dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(val), ctypes.sizeof(val))
    return val.value != 0


def _covered_monitors() -> set:
    """Monitors hidden by a maximized or full-screen window."""
    covered = set()
    if _user32 is None:
        return covered
    mons = {m[0]: m[1] for m in _monitors()}

    def cb(hwnd, _):
        if (not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd)
                or _class_name(hwnd) in _SHELL_CLASSES or _is_cloaked(hwnd)):
            return True
        hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL)
        if not hmon or int(hmon) not in mons:
            return True
        if _user32.IsZoomed(hwnd):
            covered.add(int(hmon))
            return True
        r = wt.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(r))
        ml, mt, mr, mb = mons[int(hmon)]
        if r.left <= ml and r.top <= mt and r.right >= mr and r.bottom >= mb:
            covered.add(int(hmon))
        return True

    _user32.EnumWindows(_ENUM_PROC(cb), 0)
    return covered


def _on_battery() -> bool:
    if _kernel32 is None:
        return False
    s = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return False
    return s.ACLineStatus == 0 and s.BatteryFlag != 128


def _refresh_static_wallpaper():
    """Makes Explorer repaint the normal wallpaper after the live one goes away."""
    if _user32 is None:
        return
    buf = ctypes.create_unicode_buffer(520)
    if _user32.SystemParametersInfoW(0x0073, 520, buf, 0) and buf.value:   # SPI_GETDESKWALLPAPER
        _user32.SystemParametersInfoW(20, 0, buf, 0x02)                      # SPI_SETDESKWALLPAPER


def _attach(widget: QWidget, host: Tuple[int, int, bool], rect: Tuple[int, int, int, int]) -> int:
    """Makes `widget` a child of the wallpaper layer covering `rect` (screen pixels).

    Done with plain Win32 calls on purpose: wrapping the desktop window in a Qt
    "foreign" QWindow makes it a top-level window Qt tries to close on quit,
    which can't succeed, so Qt would cancel every quit and the app would keep
    running in the background.
    """
    parent, _after, layered = host
    widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    dpr = widget.devicePixelRatioF() or 1.0
    widget.resize(round((rect[2] - rect[0]) / dpr), round((rect[3] - rect[1]) / dpr))
    hwnd = int(widget.winId())
    style = _user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    style = (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME)) | WS_CHILD
    _user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
    ex = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    ex = (ex & ~(WS_EX_TOOLWINDOW | WS_EX_APPWINDOW)) | WS_EX_NOACTIVATE
    if layered:   # 24H2's Progman has no redirection surface; children must be layered to show
        ex |= WS_EX_LAYERED
    _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
    if layered:
        _user32.SetLayeredWindowAttributes(hwnd, 0, 255, 0x2)
    _user32.SetParent(hwnd, parent)
    widget.show()
    _place(hwnd, host, rect)                         # exact pixels + z-order under the icons
    widget._hwnd = hwnd
    return hwnd


def _place(hwnd: int, host: Tuple[int, int, bool], rect: Tuple[int, int, int, int]):
    r = wt.RECT(*rect)
    _user32.MapWindowPoints(None, host[0], ctypes.byref(r), 2)
    _user32.SetWindowPos(hwnd, host[1], r.left, r.top, r.right - r.left, r.bottom - r.top,
                         SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED)
    _sink_wallpaper_layers(host, [hwnd])


def _layers_above(host: Tuple[int, int, bool], hwnds: List[int]) -> List[int]:
    """24H2: Explorer (or a vendor wallpaper app such as ASUS Aura) recreates its
    wallpaper WorkerW right under the icons, above our windows, hiding them.
    Returns every such WorkerW that sits above one of our windows."""
    if not host[2] or not hwnds:
        return []
    _user32.GetWindow.restype = wt.HWND
    ours, above, seen_ours = set(hwnds), [], 0
    child = _user32.GetWindow(host[0], 5)                 # GW_CHILD: topmost child first
    while child and seen_ours < len(ours):
        if int(child) in ours:
            seen_ours += 1
        elif _class_name(child) == "WorkerW":
            above.append(int(child))
        child = _user32.GetWindow(child, 2)               # GW_HWNDNEXT
    return above if seen_ours else []


def _sink_wallpaper_layers(host: Tuple[int, int, bool], hwnds: List[int]):
    """Moves those WorkerW windows below every other child of Progman."""
    for ww in _layers_above(host, hwnds):
        _user32.SetWindowPos(ww, HWND_BOTTOM, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE)


def _rect_of(hwnd: int) -> Tuple[int, int, int, int]:
    r = wt.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


# ── Animated scenes (GPU shaders) ────────────────────────────────────────────

_VERT = """
attribute highp vec2 pos;
void main() { gl_Position = vec4(pos, 0.0, 1.0); }
"""

_COMMON = """
#ifdef GL_ES
precision highp float;
#endif
uniform float iTime;
uniform vec2 iRes;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
    vec2 i = floor(p); vec2 f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
               mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float fbm(vec2 p) {
    float v = 0.0; float a = 0.5;
    for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.03 + vec2(1.7, 9.2); a *= 0.5; }
    return v;
}
vec3 stars(vec2 fc, float cell, float t) {
    vec2 c = floor(fc / cell); vec2 f = fract(fc / cell) - 0.5;
    float h = hash(c);
    vec2 o = (vec2(hash(c + 3.1), hash(c + 7.7)) - 0.5) * 0.8;
    float d = length(f - o);
    float tw = 0.55 + 0.45 * sin(t * (0.7 + h * 2.5) + h * 40.0);
    float b = step(0.72, h) * (1.0 - smoothstep(0.0, 0.07, d)) * tw;
    return b * mix(vec3(0.8, 0.86, 1.0), vec3(1.0, 0.9, 0.78), hash(c + 1.3));
}
"""

_SCENES = {
    "aurora": (0.4, """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes;
    float x = gl_FragCoord.x / iRes.y;
    float t = iTime * 0.06;
    vec3 col = mix(vec3(0.03, 0.06, 0.13), vec3(0.005, 0.01, 0.04), uv.y);
    col += stars(gl_FragCoord.xy, iRes.y / 22.0, iTime) * smoothstep(0.25, 0.7, uv.y);
    for (int i = 0; i < 3; i++) {
        float fi = float(i);
        float base = 0.42 + 0.11 * fi + 0.07 * sin(x * 1.3 + t * 5.0 + fi * 2.1)
                   + 0.12 * (fbm(vec2(x * 0.9 + t * 2.0 + fi * 7.0, t + fi)) - 0.5);
        float d = uv.y - base;
        float shape = d < 0.0 ? exp(d * 45.0) : exp(-d * (3.0 + fi));
        float rays = 0.45 + 0.55 * fbm(vec2(x * 9.0 + t * 6.0 + fi * 3.0, d * 1.5 + t));
        vec3 c = fi < 0.5 ? vec3(0.15, 1.0, 0.55) : (fi < 1.5 ? vec3(0.1, 0.75, 0.9) : vec3(0.65, 0.3, 1.0));
        col += c * shape * rays * (0.55 - 0.12 * fi);
    }
    float hill = 0.13 + 0.035 * sin(x * 2.3 + 1.0) + 0.05 * fbm(vec2(x * 3.0, 4.0));
    col = mix(col, vec3(0.004, 0.008, 0.02), smoothstep(hill + 0.003, hill - 0.003, uv.y));
    gl_FragColor = vec4(col, 1.0);
}"""),
    "nebula": (0.35, """
void main() {
    vec2 p = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float t = iTime * 0.025;
    vec2 q = vec2(fbm(p * 2.0 + t), fbm(p * 2.0 + vec2(5.2, 1.3) - t));
    vec2 r = vec2(fbm(p * 2.0 + 3.5 * q + vec2(1.7, 9.2) + t * 0.6),
                  fbm(p * 2.0 + 3.5 * q + vec2(8.3, 2.8) - t * 0.5));
    float f = fbm(p * 2.0 + 3.5 * r);
    vec3 col = mix(vec3(0.04, 0.01, 0.10), vec3(0.50, 0.10, 0.55), clamp(f * f * 2.2, 0.0, 1.0));
    col = mix(col, vec3(0.08, 0.30, 0.60), clamp(length(q) - 0.3, 0.0, 1.0) * 0.7);
    col = mix(col, vec3(1.0, 0.62, 0.40), clamp(r.x * r.x * 1.4 - 0.2, 0.0, 1.0) * 0.45);
    col *= 0.25 + f * 1.4;
    col += stars(gl_FragCoord.xy, iRes.y / 26.0, iTime) * 0.9;
    col *= 1.0 - 0.45 * dot(p, p);
    gl_FragColor = vec4(col, 1.0);
}"""),
    "synthwave": (0.6, """
void main() {
    vec2 p = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float hz = -0.06;
    vec3 col;
    if (p.y > hz) {
        float h = (p.y - hz) / (0.5 - hz);
        col = mix(vec3(1.0, 0.38, 0.45), vec3(0.07, 0.02, 0.17), pow(h, 0.55));
        col += stars(gl_FragCoord.xy, iRes.y / 24.0, iTime) * smoothstep(0.35, 0.9, h);
        vec2 sc = vec2(0.0, hz + 0.16);
        float R = 0.21;
        float d = length(p - sc);
        float sy = (p.y - sc.y) / R;
        float gap = 1.0 - step(0.0, sin(sy * 22.0 + iTime * 1.2)) * step(sy, 0.15) * smoothstep(0.15, -0.6, sy);
        vec3 sun = mix(vec3(1.0, 0.2, 0.55), vec3(1.0, 0.85, 0.3), clamp(sy * 0.5 + 0.5, 0.0, 1.0));
        col = mix(col, sun, (1.0 - smoothstep(R - 0.003, R + 0.003, d)) * gap);
        col += vec3(1.0, 0.35, 0.6) * 0.22 * exp(-max(d - R, 0.0) * 9.0);
        float m = hz + 0.05 + 0.10 * fbm(vec2(p.x * 3.0, 1.0)) * smoothstep(0.05, 0.6, abs(p.x));
        col = mix(col, vec3(0.06, 0.01, 0.12), smoothstep(m + 0.002, m - 0.002, p.y));
    } else {
        float z = 0.22 / (hz - p.y + 0.002);
        vec2 g = vec2(p.x * z, z + iTime * 1.1);
        vec2 gl = abs(fract(g) - 0.5);
        float w = 0.012 * z;
        float line = max(smoothstep(0.5 - w, 0.5, gl.x), smoothstep(0.5 - w, 0.5, gl.y));
        float fade = exp(-z * 0.06);
        col = vec3(0.05, 0.0, 0.10) + vec3(1.0, 0.2, 0.85) * line * fade;
        col += vec3(1.0, 0.3, 0.6) * 0.35 * exp((p.y - hz) * 30.0);
    }
    gl_FragColor = vec4(col, 1.0);
}"""),
    "bokeh": (0.5, """
void main() {
    vec2 p = gl_FragCoord.xy / iRes.y;
    float aspect = iRes.x / iRes.y;
    vec3 col = mix(vec3(0.05, 0.03, 0.10), vec3(0.01, 0.02, 0.05), gl_FragCoord.y / iRes.y);
    for (int i = 0; i < 26; i++) {
        float fi = float(i);
        float h = hash(vec2(fi, 1.3));
        vec2 c = vec2(fract(h * 7.31 + 0.03 * sin(iTime * 0.13 + fi)) * aspect,
                      fract(hash(vec2(fi, 4.2)) + iTime * 0.008 * (0.4 + h)) * 1.4 - 0.2);
        float r = 0.035 + 0.10 * hash(vec2(fi, 9.1));
        float d = length(p - c);
        float disc = 1.0 - smoothstep(r * 0.9, r, d);
        float rim = disc * smoothstep(r * 0.6, r, d);
        float a = disc * (0.10 + 0.14 * hash(vec2(fi, 2.2))) + rim * 0.08;
        vec3 cc = mix(vec3(1.0, 0.62, 0.32), vec3(0.45, 0.6, 1.0), hash(vec2(fi, 5.5)));
        cc = mix(cc, vec3(1.0, 0.4, 0.75), step(0.8, hash(vec2(fi, 6.6))));
        col += cc * a * (0.65 + 0.35 * sin(iTime * 0.6 + fi * 1.7));
    }
    gl_FragColor = vec4(col, 1.0);
}"""),
    "starfield": (0.5, """
void main() {
    vec2 p = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float t = iTime * 0.035;
    vec3 col = vec3(0.0, 0.004, 0.02);
    col += vec3(0.10, 0.04, 0.18) * fbm(p * 1.5 + t * 0.3) * 0.7;
    col += vec3(0.02, 0.08, 0.15) * fbm(p * 2.5 - t * 0.2) * 0.6;
    for (int i = 0; i < 5; i++) {
        float fi = float(i);
        float depth = fract(fi * 0.2 + t);
        float scale = mix(28.0, 1.5, depth);
        float fade = smoothstep(0.0, 0.3, depth) * (1.0 - smoothstep(0.85, 1.0, depth));
        vec2 q = p * scale + fi * 13.7;
        vec2 c = floor(q); vec2 f = fract(q) - 0.5;
        float h = hash(c);
        vec2 o = (vec2(hash(c + 1.7), hash(c + 3.9)) - 0.5) * 0.7;
        float d = length(f - o);
        float b = (1.0 - smoothstep(0.0, 0.045, d)) + 0.2 * (1.0 - smoothstep(0.0, 0.2, d));
        col += b * fade * step(0.55, h) * mix(vec3(0.7, 0.8, 1.0), vec3(1.0, 0.85, 0.7), hash(c + 5.0));
    }
    gl_FragColor = vec4(col, 1.0);
}"""),
    "ocean": (0.5, """
void main() {
    vec2 p = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float hz = -0.02;
    vec2 moon = vec2(0.32, 0.24);
    vec3 col;
    if (p.y > hz) {
        col = mix(vec3(0.16, 0.20, 0.38), vec3(0.01, 0.02, 0.07), smoothstep(hz, 0.45, p.y));
        col += stars(gl_FragCoord.xy, iRes.y / 24.0, iTime) * smoothstep(0.05, 0.35, p.y);
        float d = length(p - moon);
        col += vec3(0.9, 0.92, 0.8) * (1.0 - smoothstep(0.055, 0.058, d));
        col += vec3(0.5, 0.55, 0.7) * 0.25 * exp(-d * 7.0);
        col += vec3(0.3, 0.3, 0.45) * 0.12 * fbm(vec2(p.x * 3.0 + iTime * 0.01, p.y * 8.0));
    } else {
        float z = 1.0 / (hz - p.y + 0.015);
        vec2 w = vec2(p.x * z * 0.5, z);
        float n = fbm(vec2(w.x * 3.0 + iTime * 0.05, w.y * 0.9 - iTime * 0.35));
        float n2 = noise(vec2(w.x * 14.0, w.y * 3.0 - iTime * 1.1));
        col = mix(vec3(0.03, 0.06, 0.14), vec3(0.01, 0.02, 0.05), smoothstep(hz, -0.5, p.y));
        col += vec3(0.12, 0.18, 0.32) * n * 0.6;
        float path = exp(-pow((p.x - moon.x) * (5.0 + z * 0.08), 2.0));
        float glint = smoothstep(0.55, 0.85, n2 * 0.6 + n * 0.6);
        col += vec3(0.95, 0.92, 0.75) * path * glint * 0.9;
        col += vec3(0.3, 0.32, 0.45) * exp((p.y - hz) * 60.0) * 0.4;
    }
    gl_FragColor = vec4(col, 1.0);
}"""),
}

assert set(_SCENES) == set(store.SCENES), "every scene needs a shader and a label"

_GL_TRIANGLES, _GL_FLOAT = 0x0004, 0x1406
_GL_BGRA, _GL_UNSIGNED_BYTE = 0x80E1, 0x1401


class _SceneRenderer:
    """Renders one shader scene off-screen on the GPU and reads the frame back."""

    def __init__(self, scene: str):
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram

        self.scene = scene
        self.ctx = QOpenGLContext()
        if not self.ctx.create():
            raise RuntimeError("no OpenGL context")
        self.surface = QOffscreenSurface()
        self.surface.setFormat(self.ctx.format())
        self.surface.create()
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("could not use OpenGL")
        self.f = self.ctx.functions()
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERT)
                and prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment,
                                                 _COMMON + _SCENES[scene][1])):
            raise RuntimeError(prog.log())
        prog.bindAttributeLocation("pos", 0)
        if not prog.link():
            raise RuntimeError(prog.log())
        self.prog = prog
        self.vbo = QOpenGLBuffer()
        self.vbo.create()
        self.vbo.bind()
        data = array("f", [-1.0, -1.0, 3.0, -1.0, -1.0, 3.0]).tobytes()   # one big triangle
        self.vbo.allocate(data, len(data))
        self.vbo.release()
        self.fbo = None
        self.buf = bytearray()
        self.ctx.doneCurrent()

    def render(self, out_w: int, out_h: int, t: float) -> QImage:
        """Frame for an out_w × out_h window, drawn smaller (soft scenes look the same)."""
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        s = _SCENES[self.scene][0]
        w, h = max(16, int(out_w * s)), max(16, int(out_h * s))
        self.ctx.makeCurrent(self.surface)
        fresh = self.fbo is None or self.fbo.width() != w or self.fbo.height() != h
        if fresh:
            self.fbo = QOpenGLFramebufferObject(w, h)
            self.buf = bytearray(w * h * 4)
        self.fbo.bind()
        if not fresh:
            # Read the frame queued last time: the GPU finished it long ago, so the
            # CPU doesn't sit waiting for the shader (that wait costs real CPU time).
            self.f.glReadPixels(0, 0, w, h, _GL_BGRA, _GL_UNSIGNED_BYTE, self.buf)
        self.prog.bind()
        self.vbo.bind()
        self.prog.enableAttributeArray(0)
        self.prog.setAttributeBuffer(0, _GL_FLOAT, 0, 2, 0)
        self.prog.setUniformValue("iRes", QVector2D(float(w), float(h)))
        self.prog.setUniformValue1f("iTime", float(t))
        self.f.glViewport(0, 0, w, h)
        self.f.glDrawArrays(_GL_TRIANGLES, 0, 3)
        if fresh:    # first frame: nothing queued yet, so wait for this one once
            self.f.glReadPixels(0, 0, w, h, _GL_BGRA, _GL_UNSIGNED_BYTE, self.buf)
        else:
            self.f.glFlush()
        self.prog.disableAttributeArray(0)
        self.vbo.release()
        self.prog.release()
        self.fbo.release()
        self.ctx.doneCurrent()
        # GL rows run bottom-up; the canvas flips while painting
        return QImage(bytes(self.buf), w, h, w * 4, QImage.Format.Format_RGB32)

    def close(self):
        try:
            self.ctx.makeCurrent(self.surface)
            self.fbo = None
            self.vbo.destroy()
            self.prog = None
            self.ctx.doneCurrent()
        except RuntimeError:
            pass


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class _Canvas(QWidget):
    """The wallpaper window: shows the latest frame, scaled to fill / fit / stretch.

    Frames are drawn with plain GDI (SetDIBitsToDevice) at the window's real pixel
    size, read from Windows. Qt's own painting can't be used here: Qt still thinks
    this is a framed top-level window, clamps it to the work area and subtracts a
    border, so its picture came out ~1% too small, leaving black strips at the
    right and bottom edges.
    """

    def __init__(self):
        super().__init__()
        # No window flags on purpose: Frameless / Tool / no-focus windows don't show up
        # once moved into Progman. As a WS_CHILD it gets no taskbar button or focus anyway.
        # No WA_TransparentForMouseEvents either (same problem); the icon view above
        # covers the desktop, so clicks never reach us.
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)      # Qt doesn't paint; we do
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.image: Optional[QImage] = None
        self.flipped = False
        self.fit = "fill"
        self._frame: Optional[QImage] = None      # the picture at the window's exact size
        self._hwnd = 0

    def paintEngine(self):                        # with WA_PaintOnScreen: no Qt painting at all
        return None

    def set_image(self, img: Optional[QImage], flipped: bool = False):
        self.image, self.flipped = img, flipped
        if (img is not None and not flipped and img.size() == QSize(*self.physical_size())
                and img.format() in (QImage.Format.Format_RGB32, QImage.Format.Format_ARGB32_Premultiplied)):
            self._frame = img                    # already screen-sized: no scaling copy needed
        else:
            self._compose()
        self._blit()

    def physical_size(self) -> Tuple[int, int]:
        if self._hwnd and _user32 is not None:
            r = wt.RECT()
            _user32.GetClientRect(self._hwnd, ctypes.byref(r))
            if r.right > 0 and r.bottom > 0:
                return r.right, r.bottom
        dpr = self.devicePixelRatioF() or 1.0
        return max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))

    def _compose(self):
        """Scales the current image into a buffer exactly the window's size."""
        pw, ph = self.physical_size()
        if self._frame is None or self._frame.width() != pw or self._frame.height() != ph:
            self._frame = QImage(pw, ph, QImage.Format.Format_RGB32)
        frame, img = self._frame, self.image
        p = QPainter(frame)
        r = QRectF(0, 0, pw, ph)
        if img is None or img.isNull():
            p.fillRect(r, Qt.GlobalColor.black)
            p.end()
            return
        iw, ih = img.width(), img.height()
        if self.fit == "stretch":
            target = r
        else:
            k = (max if self.fit == "fill" else min)(pw / iw, ph / ih)
            tw, th = iw * k, ih * k
            target = QRectF((pw - tw) / 2, (ph - th) / 2, tw, th)
            if not target.contains(r):
                p.fillRect(r, Qt.GlobalColor.black)
        same_size = abs(target.width() - iw) < 1 and abs(target.height() - ih) < 1
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not same_size)
        if self.flipped:                          # GL frames are stored bottom-up
            p.translate(0, ph)
            p.scale(1, -1)
            target.moveTop(ph - target.bottom())
        p.drawImage(target, img)
        p.end()

    def _blit(self):
        frame = self._frame
        if not self._hwnd or _user32 is None or frame is None or frame.isNull():
            return
        w, h = frame.width(), frame.height()
        bih = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        # our own buffer, never shared, so bits() hands back its memory without a copy
        buf = (ctypes.c_char * frame.sizeInBytes()).from_buffer(frame.bits())
        hdc = _user32.GetDC(self._hwnd)
        if not hdc:
            return
        try:
            _gdi32.SetDIBitsToDevice(hdc, 0, 0, w, h, 0, 0, 0, h, buf, ctypes.byref(bih), 0)
        finally:
            _user32.ReleaseDC(self._hwnd, hdc)

    def paintEvent(self, _e):                     # Windows asked for a repaint (e.g. uncovered)
        if self._frame is None or self._frame.size() != QSize(*self.physical_size()):
            self._compose()
        self._blit()


class _VideoFeed(QObject):
    """Qt Multimedia player whose frames are turned into images on a worker thread.

    No Python ever runs on Qt's decoder thread. If it did, it would need the GIL
    while the main thread, holding the GIL inside player.pause() / stop() /
    setSource(), waits for the decoder thread: a deadlock that froze the whole
    app ("not responding") the moment a wallpaper was paused or changed.
    """

    frame_ready = Signal()

    def __init__(self, canvas: _Canvas, with_sound: bool):
        super().__init__(canvas)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
        self.canvas = canvas
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.audio = None
        if with_sound:
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._pending = None                 # frame waiting for the worker
        self._latest: Optional[QImage] = None
        self._busy = False
        self._alive = True
        self._target = (1920, 1080)
        self._min_gap = 1.0 / 24
        self._next_due = 0.0
        self.hold = False
        # queued: the slot runs on the main thread, never on the decoder thread
        self.sink.videoFrameChanged.connect(self._on_frame, Qt.ConnectionType.QueuedConnection)
        self.frame_ready.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=self._worker, name="live-wallpaper-frames", daemon=True).start()

    def _on_frame(self, frame):
        # Main thread. Skip frames while the worker is busy or the cap isn't due yet.
        now = time.perf_counter()
        if self._busy or not self._alive or not frame.isValid() or now < self._next_due - self._min_gap * 0.3:
            return
        # evenly spaced frames at the cap (a 30 fps video capped at 24 keeps 24, not 15)
        self._next_due = max(self._next_due + self._min_gap, now - self._min_gap)
        self._busy = True
        with self._lock:
            self._pending = frame
        self._wake.set()

    def _worker(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            if not self._alive:
                return
            with self._lock:
                frame, self._pending = self._pending, None
            if frame is None:
                continue
            try:
                img = frame.toImage()
                if img.format() not in (QImage.Format.Format_RGB32, QImage.Format.Format_ARGB32_Premultiplied):
                    img = img.convertToFormat(QImage.Format.Format_RGB32)   # plain copy when painting
                tw, th = self._target
                if img.width() > tw * 1.4 and img.height() > th * 1.4:   # e.g. 4K on a 1080p screen
                    img = img.scaled(QSize(tw, th), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                     Qt.TransformationMode.SmoothTransformation)
            except Exception:
                img = None
            del frame
            with self._lock:
                self._latest = img
            if self._alive:
                self.frame_ready.emit()

    def _deliver(self):
        with self._lock:
            img, self._latest = self._latest, None
        self._busy = False
        if img is not None and self._alive:
            self._target = self.canvas.physical_size()
            self.canvas.set_image(img)
            if self.hold:        # big video still being copied: show one still frame
                self.player.pause()

    def load(self, path: str, play: bool):
        self.player.setSource(QUrl.fromLocalFile(path))
        if play:
            self.player.play()

    def stop(self):
        self._alive = False
        self._wake.set()                     # let the worker thread finish
        try:
            self.sink.videoFrameChanged.disconnect(self._on_frame)
        except (RuntimeError, TypeError):
            pass
        self.player.stop()


# ── One wallpaper window per monitor ─────────────────────────────────────────

class _Surface:
    def __init__(self, cfg: dict, hmon: int, rect, with_sound: bool):
        self.hmon, self.rect = hmon, rect
        self.kind = cfg["kind"]
        self.hwnd = 0
        self.paused = False
        self.canvas = _Canvas()
        self.widget = self.canvas
        self.video: Optional[_VideoFeed] = None
        self.renderer: Optional[_SceneRenderer] = None
        self._timer: Optional[QTimer] = None
        if self.kind == "video":
            self.video = _VideoFeed(self.canvas, with_sound)
        else:
            self.renderer = _SceneRenderer(cfg["scene"])
            self._time = random.uniform(0.0, 60.0)
            self._last = time.perf_counter()
            self._timer = QTimer(self.canvas)
            self._timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._timer.timeout.connect(self._frame)
        self.apply_options(cfg)

    @property
    def player(self):
        return self.video.player if self.video else None

    def _frame(self):
        now = time.perf_counter()
        self._time += min(0.1, now - self._last)
        self._last = now
        w, h = self.canvas.physical_size()
        try:
            self.canvas.set_image(self.renderer.render(w, h, self._time), flipped=True)
        except Exception as e:
            print(f"[live_wallpaper] scene stopped: {e}")
            self._timer.stop()

    def apply_options(self, cfg: dict):
        self.canvas.fit = cfg["fit"] if self.kind == "video" else "fill"
        if self.kind == "video":
            self.video._min_gap = 1.0 / max(1, int(cfg["fps"]))
            self.video.player.setPlaybackRate(float(cfg["speed"]))
            if self.video.audio is not None:
                self.video.audio.setMuted(bool(cfg["muted"]))
                self.video.audio.setVolume(float(cfg["volume"]))
        else:
            self._timer.setInterval(max(8, int(1000 / max(1, cfg["fps"]))))
        self.canvas.update()

    def start(self, path: str = "", hold: bool = False):
        if self.kind == "video":
            self.video.hold = hold
            self.video.load(path, play=not self.paused or hold)
        else:
            self._last = time.perf_counter()
            self._frame()
            if not self.paused:
                self._timer.start()

    def set_paused(self, paused: bool):
        if paused == self.paused:
            return
        self.paused = paused
        if self.kind == "video":
            if paused:
                self.video.player.pause()
            elif not self.video.hold:
                self.video.player.play()
        elif paused:
            self._timer.stop()
        else:
            self._last = time.perf_counter()
            self._timer.start()

    def snapshot(self) -> Optional[QImage]:
        img = self.canvas.image
        if img is None or img.isNull():
            return None
        return img.mirrored(False, True) if self.canvas.flipped else img.copy()

    def close(self):
        try:
            if self._timer is not None:
                self._timer.stop()
            if self.video is not None:
                self.video.stop()
            if self.renderer is not None:
                self.renderer.close()
            self.canvas.hide()
            if self.hwnd and _user32 is not None:
                _user32.SetParent(self.hwnd, None)
            self.canvas.deleteLater()
        except RuntimeError:
            pass


# ── Smooth copies of big videos ──────────────────────────────────────────────

_NO_WINDOW, _BELOW_NORMAL = 0x08000000, 0x00004000


def _probe(path: str) -> Optional[dict]:
    """width, height, fps and bitrate of the first video stream (needs ffprobe)."""
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,avg_frame_rate,r_frame_rate,bit_rate:format=bit_rate",
             "-of", "json", path],
            capture_output=True, text=True, timeout=20, creationflags=_NO_WINDOW)
        data = json.loads(out.stdout or "{}")
        st = (data.get("streams") or [{}])[0]

        def rate(txt):
            try:
                n, d = str(txt).split("/")
                return float(n) / float(d) if float(d) else 0.0
            except ValueError:
                return 0.0
        return {"w": int(st.get("width") or 0), "h": int(st.get("height") or 0),
                "fps": rate(st.get("avg_frame_rate")) or rate(st.get("r_frame_rate")),
                "bitrate": int(st.get("bit_rate") or (data.get("format") or {}).get("bit_rate") or 0)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _needs_copy(info: dict, target: Tuple[int, int], fps: int) -> bool:
    tw, th = target
    return (info["w"] * info["h"] > tw * th * 1.3      # e.g. 4K on a 1080p screen
            or info["fps"] > fps + 1                    # 60 fps when 30 is enough
            or info["bitrate"] > 25_000_000)


def _cache_path(src: str, target: Tuple[int, int], fps: int) -> Path:
    st = os.stat(src)
    key = f"{os.path.abspath(src).lower()}|{st.st_size}|{int(st.st_mtime)}|{target[0]}x{target[1]}|{fps}"
    name = f"{Path(src).stem[:40]}_{hashlib.sha1(key.encode()).hexdigest()[:10]}.mp4"
    return store.CACHE_DIR / name


def _trim_cache(keep: int = 10):
    try:
        files = sorted(store.CACHE_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


class _VideoOptimizer(QObject):
    """Makes screen-sized 30 fps copies in a background thread, one at a time."""

    finished = Signal(str, str)          # source, copy ("" if it failed or wasn't needed)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy_with = ""
        self._proc: Optional[subprocess.Popen] = None

    def start(self, src: str, target: Tuple[int, int], fps: int):
        if self.busy_with == src:
            return
        self.cancel()
        self.busy_with = src
        threading.Thread(target=self._run, args=(src, target, fps), daemon=True).start()

    def cancel(self):
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
        self.busy_with = ""

    def _run(self, src: str, target: Tuple[int, int], fps: int):
        result = ""
        try:
            ffmpeg = shutil.which("ffmpeg")
            info = _probe(src)
            if ffmpeg and info and info["w"] and _needs_copy(info, target, fps):
                out = _cache_path(src, target, fps)
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_suffix(".part.mp4")
                vf = [f"fps={fps}"] if info["fps"] > fps + 1 else []
                if info["w"] * info["h"] > target[0] * target[1] * 1.3:
                    vf.insert(0, f"scale={target[0]}:{target[1]}:force_original_aspect_ratio=increase"
                                 ":force_divisible_by=2:flags=lanczos")
                cmd = [ffmpeg, "-loglevel", "error", "-y", "-i", src]
                if vf:
                    cmd += ["-vf", ",".join(vf)]
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k", str(tmp)]
                print(f"[live_wallpaper] making a smooth copy of {Path(src).name} "
                      f"({info['w']}x{info['h']} @ {info['fps']:.0f} fps)")
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        creationflags=_NO_WINDOW | _BELOW_NORMAL)
                self._proc = proc
                _out, err = proc.communicate()
                if proc.returncode == 0 and tmp.exists() and self.busy_with == src:
                    os.replace(tmp, out)
                    result = str(out)
                    _trim_cache()
                else:
                    tmp.unlink(missing_ok=True)
                    if self.busy_with == src:
                        print(f"[live_wallpaper] ffmpeg failed: {(err or b'').decode(errors='ignore')[-300:]}")
        except Exception as e:
            print(f"[live_wallpaper] could not optimize {src!r}: {e}")
        if self.busy_with == src:
            self.busy_with = ""
            self._proc = None
            self.finished.emit(src, result)


# ── Manager ──────────────────────────────────────────────────────────────────

class LiveWallpaperManager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = store.load()
        self._seen_next = self.cfg["next_seq"]
        self._game_paused = False        # game_mode.py
        self._mtime = self._config_mtime()
        self._host: Optional[Tuple[int, int, bool]] = None
        self.surfaces: List[_Surface] = []
        self._errors = 0
        self._optimizer = _VideoOptimizer(self)
        self._optimizer.finished.connect(self._on_optimized)

        self._tick_timer = QTimer(self)                  # auto-pause, Explorer restarts, JARVIS changes
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start(1000)
        self._rotate_timer = QTimer(self)
        self._rotate_timer.timeout.connect(lambda: self.next_wallpaper())
        self._rebuild_timer = QTimer(self)               # monitors plugged in / out, DPI changes
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.timeout.connect(self.apply)

        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda *_: self._rebuild_timer.start(1500))
            app.screenRemoved.connect(lambda *_: self._rebuild_timer.start(1500))
            app.aboutToQuit.connect(self._teardown)
        if self.cfg["enabled"]:
            QTimer.singleShot(800, self.apply)

    # settings
    @staticmethod
    def _config_mtime() -> float:
        try:
            return store.CONFIG_PATH.stat().st_mtime
        except OSError:
            return 0.0

    def save(self):
        store.save(self.cfg)
        self._mtime = self._config_mtime()

    # building
    def _teardown(self):
        had = bool(self.surfaces)
        for s in self.surfaces:
            s.close()
        self.surfaces = []
        self._rotate_timer.stop()
        if had:
            _refresh_static_wallpaper()

    def apply(self):
        """(Re)creates the wallpaper windows from the settings."""
        self._teardown()
        if not self.cfg["enabled"] or _user32 is None:
            return
        if self.cfg["kind"] == "video" and not os.path.isfile(self.cfg["path"]):
            print(f"[live_wallpaper] video not found: {self.cfg['path']!r}; using a scene")
            self.cfg["kind"] = "scene"
        source = self._source_for(self.cfg["path"]) if self.cfg["kind"] == "video" else ""
        self._host = _desktop_host()
        if self._host is None:
            print("[live_wallpaper] desktop window not found")
            return
        mons = _monitors()
        if self.cfg["monitors"] == "primary":
            mons = mons[:1]
        for i, (hmon, rect, _primary) in enumerate(mons):
            try:
                s = _Surface(self.cfg, hmon, rect, with_sound=(i == 0))
                s.hwnd = _attach(s.canvas, self._host, rect)
                if s.kind == "video":
                    s.player.errorOccurred.connect(self._on_error)
                s.start(source, hold=self.optimizing())
                self.surfaces.append(s)
            except Exception as e:
                print(f"[live_wallpaper] could not start on monitor {i + 1}: {e}")
        self._update_rotation()
        self._tick()
        QTimer.singleShot(1500, self._tick)              # Explorer may rebuild its layer just after

    def _update_rotation(self):
        mins = int(self.cfg["rotate_minutes"])
        if mins > 0 and self.surfaces:
            self._rotate_timer.start(mins * 60_000)
        else:
            self._rotate_timer.stop()

    # smooth copies
    def _copy_settings(self) -> Tuple[Tuple[int, int], int]:
        mons = _monitors() or [(0, (0, 0, 1920, 1080), True)]
        if self.cfg["monitors"] == "primary":
            mons = mons[:1]
        w, h = max(((r[2] - r[0], r[3] - r[1]) for _m, r, _p in mons), key=lambda s: s[0] * s[1])
        # the copy plays at the frame rate shown, so the decoder never makes frames we drop
        return (w, h), max(10, min(60, int(self.cfg["fps"])))

    def _source_for(self, path: str) -> str:
        """The file to actually play: a ready smooth copy, else the original (and start a copy)."""
        if not self.cfg.get("optimize", True) or path.lower().endswith(".gif"):
            self._optimizer.cancel()
            return path
        try:
            target, fps = self._copy_settings()
            copy = _cache_path(path, target, fps)
        except OSError:
            return path
        if copy.exists():
            self._optimizer.cancel()
            return str(copy)
        self._optimizer.start(path, target, fps)
        return path

    def _on_optimized(self, src: str, copy: str):
        if self.cfg["kind"] != "video" or os.path.normcase(self.cfg["path"]) != os.path.normcase(src):
            return
        if not copy:                     # not needed, or ffmpeg missing / failed: play the original
            for s in self.surfaces:
                if s.kind == "video" and s.video.hold:
                    s.video.hold = False
                    if not s.paused:
                        s.video.player.play()
            return
        print(f"[live_wallpaper] smooth copy ready: {copy}")
        for s in self.surfaces:
            if s.kind == "video":
                s.start(copy)

    def optimizing(self) -> bool:
        return bool(self._optimizer.busy_with)

    def _on_error(self, _err, message: str = ""):
        print(f"[live_wallpaper] can't play {self.cfg['path']!r}: {message}")
        self._errors += 1
        if self._errors < len(self._playlist()):
            QTimer.singleShot(500, self.next_wallpaper)
        else:
            self._errors = 0
            self.cfg["kind"] = "scene"
            QTimer.singleShot(0, self.apply)

    # periodic check
    def _tick(self):
        mtime = self._config_mtime()
        if mtime != self._mtime:                         # changed by JARVIS (or by hand)
            self._mtime = mtime
            old, self.cfg = self.cfg, store.load()
            if self.cfg["next_seq"] != self._seen_next:
                self._seen_next = self.cfg["next_seq"]
                self.cfg["paused"] = False
                if self._same_build(old) and self.surfaces:
                    self.next_wallpaper()
                    return
            if not self._same_build(old) or not self.surfaces:
                self.apply()
                return
            for s in self.surfaces:
                s.apply_options(self.cfg)
            self._update_rotation()

        if not self.surfaces:
            return
        host_ok = (self._host is not None and _user32.IsWindow(self._host[0])
                   and all(_user32.GetParent(s.hwnd) == self._host[0] for s in self.surfaces))
        if not host_ok:                                  # Explorer restarted
            self.apply()
            return
        for s in self.surfaces:                          # Explorer or Qt moved us
            if _rect_of(s.hwnd) != tuple(s.rect):
                _place(s.hwnd, self._host, s.rect)
        _sink_wallpaper_layers(self._host, [s.hwnd for s in self.surfaces])   # wallpaper put over ours

        global_pause = (self.cfg["paused"] or self._game_paused
                        or (self.cfg["pause_battery"] and _on_battery()))
        covered = _covered_monitors() if (self.cfg["pause_covered"] and not global_pause) else set()
        for s in self.surfaces:
            s.set_paused(global_pause or s.hmon in covered)

    def _same_build(self, old: dict) -> bool:
        keys = ("enabled", "kind", "monitors") + (("path",) if self.cfg["kind"] == "video" else ("scene",))
        return all(old.get(k) == self.cfg.get(k) for k in keys)

    # actions
    def set_enabled(self, on: bool):
        self.cfg["enabled"] = bool(on)
        if on:
            self.cfg["paused"] = False
        self.save()
        self.apply()

    def set_scene(self, key: str):
        self.cfg.update(enabled=True, paused=False, kind="scene", scene=key)
        self.save()
        self.apply()

    def set_video(self, path: str):
        if not path or not os.path.isfile(path):
            return
        self.cfg.update(enabled=True, paused=False, kind="video", path=path)
        self._errors = 0
        self.save()
        if self.surfaces and all(s.kind == "video" for s in self.surfaces):
            source = self._source_for(path)
            for s in self.surfaces:
                s.start(source, hold=self.optimizing())
            self._update_rotation()
        else:
            self.apply()

    def _playlist(self) -> List[str]:
        if self.cfg["kind"] != "video" or not self.cfg["path"]:
            return []
        return store.videos_in(os.path.dirname(self.cfg["path"]))

    def next_wallpaper(self, step: int = 1):
        if self.cfg["kind"] == "scene":
            keys = list(store.SCENES)
            i = keys.index(self.cfg["scene"]) if self.cfg["scene"] in keys else 0
            self.set_scene(keys[(i + step) % len(keys)])
            return
        items = self._playlist()
        if len(items) < 2:
            return
        cur = self.cfg["path"]
        if self.cfg["shuffle"]:
            nxt = random.choice([p for p in items if os.path.normcase(p) != os.path.normcase(cur)])
        else:
            norm = [os.path.normcase(p) for p in items]
            i = norm.index(os.path.normcase(cur)) if os.path.normcase(cur) in norm else -1
            nxt = items[(i + step) % len(items)]
        self.set_video(nxt)

    def set_game_paused(self, on: bool):
        """Game mode: freeze every surface now (and keep it frozen) without touching the config."""
        self._game_paused = bool(on)
        for s in self.surfaces:
            s.set_paused(self._game_paused or self.cfg["paused"])
        if not on:
            self._tick()

    def set_option(self, key: str, value):
        self.cfg[key] = value
        self.save()
        if key in ("monitors",) or (key == "fps" and self.cfg.get("optimize", True)
                                    and self.cfg.get("kind") == "video"):
            self.apply()                     # monitors changed, or a copy at the new rate is wanted
            return
        for s in self.surfaces:
            s.apply_options(self.cfg)
        self._update_rotation()
        self._tick()

    def choose_video(self, parent: Optional[QWidget] = None):
        store.LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
        start = os.path.dirname(self.cfg["path"]) if self.cfg["path"] else str(store.LIBRARY_DIR)
        exts = " ".join(f"*{e}" for e in store.VIDEO_EXTS)
        path, _ = QFileDialog.getOpenFileName(parent, "Choose a live wallpaper", start or "",
                                              f"Videos and GIFs ({exts})")
        if path:
            self.set_video(os.path.normpath(path))

    def choose_folder(self, parent: Optional[QWidget] = None):
        folder = QFileDialog.getExistingDirectory(parent, "Choose a folder of videos",
                                                  str(store.LIBRARY_DIR))
        vids = store.videos_in(folder) if folder else []
        if vids:
            self.set_video(os.path.normpath(vids[0]))

    def open_library(self):
        store.LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(store.LIBRARY_DIR)))

    def save_frame_as_wallpaper(self) -> Optional[str]:
        """Saves what's on screen as the normal Windows wallpaper (shown when live is off)."""
        if not self.surfaces:
            return None
        img = self.surfaces[0].snapshot()
        if img is None or img.isNull():
            return None
        store.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = store.SNAPSHOT_DIR / f"live_frame_{int(time.time())}.png"
        img.save(str(path))
        try:
            from tools.wallpaper import set_desktop_wallpaper
            set_desktop_wallpaper(str(path))
        except Exception as e:
            print(f"[live_wallpaper] could not set static wallpaper: {e}")
        return str(path)

    # menu shared by the tray and the pet's right-click
    def populate_menu(self, menu: QMenu):
        cfg = self.cfg

        def check(m, text, on, slot):
            a = QAction(text, m)
            a.setCheckable(True)
            a.setChecked(bool(on))
            a.toggled.connect(slot)
            m.addAction(a)
            return a

        def radio(parent_menu, title, options, current, setter):
            sub = parent_menu.addMenu(title)
            grp = QActionGroup(sub)
            for key, label in options:
                a = QAction(label, sub)
                a.setCheckable(True)
                a.setChecked(key == current)
                a.triggered.connect(lambda _=False, k=key: setter(k))
                grp.addAction(a)
                sub.addAction(a)
            return sub

        check(menu, "Live Wallpaper On", cfg["enabled"], self.set_enabled)
        if self.optimizing():
            busy = QAction("⏳ Making a smooth copy of this video…", menu)
            busy.setEnabled(False)
            menu.addAction(busy)
        if cfg["enabled"]:
            check(menu, "Pause", cfg["paused"], lambda on: self.set_option("paused", bool(on)))
            nxt = QAction("Next Wallpaper ⏭", menu)
            nxt.triggered.connect(lambda: self.next_wallpaper())
            menu.addAction(nxt)
        menu.addSeparator()

        current_scene = cfg["scene"] if cfg["kind"] == "scene" else None
        radio(menu, "Animated Scenes 🌌", list(store.SCENES.items()), current_scene, self.set_scene)

        vids = menu.addMenu("My Videos 🎬")
        lib = store.library()
        cur = os.path.normcase(cfg["path"]) if cfg["kind"] == "video" else ""
        if lib:
            grp = QActionGroup(vids)
            for path in lib[:20]:
                a = QAction(Path(path).stem[:48], vids)
                a.setCheckable(True)
                a.setChecked(os.path.normcase(path) == cur)
                a.triggered.connect(lambda _=False, p=path: self.set_video(p))
                grp.addAction(a)
                vids.addAction(a)
        else:
            hint = QAction("Drop videos in the wallpaper folder", vids)
            hint.setEnabled(False)
            vids.addAction(hint)
        vids.addSeparator()
        open_lib = QAction("Open Wallpaper Folder…", vids)
        open_lib.triggered.connect(self.open_library)
        vids.addAction(open_lib)

        pick = QAction("Choose Video or GIF… 📂", menu)
        pick.triggered.connect(lambda: self.choose_video())
        menu.addAction(pick)
        pick_dir = QAction("Play a Folder of Videos… 🗂️", menu)
        pick_dir.triggered.connect(lambda: self.choose_folder())
        menu.addAction(pick_dir)

        opts = menu.addMenu("Options ⚙️")
        radio(opts, "Video Fit", list(store.FITS.items()), cfg["fit"], lambda k: self.set_option("fit", k))
        radio(opts, "Video Speed", [(s, f"{s:g}×") for s in store.SPEEDS], cfg["speed"],
              lambda k: self.set_option("speed", k))
        check(opts, "Play Video Sound 🔊", not cfg["muted"], lambda on: self.set_option("muted", not on))
        radio(opts, "Volume", [(v, f"{int(v * 100)}%") for v in (0.1, 0.25, 0.5, 0.75, 1.0)],
              cfg["volume"], lambda k: self.set_option("volume", k))
        radio(opts, "Change Wallpaper Every",
              [(m, "Never" if m == 0 else f"{m} minutes") for m in store.ROTATE_CHOICES],
              cfg["rotate_minutes"], lambda k: self.set_option("rotate_minutes", k))
        check(opts, "Shuffle Folder", cfg["shuffle"], lambda on: self.set_option("shuffle", bool(on)))
        radio(opts, "Monitors", [("all", "All Monitors"), ("primary", "Main Monitor Only")],
              cfg["monitors"], lambda k: self.set_option("monitors", k))
        radio(opts, "Frame Rate", [(f, f"{f} fps" + (" (lightest)" if f == 15 else "")) for f in store.FPS_CHOICES],
              cfg["fps"], lambda k: self.set_option("fps", k))
        opts.addSeparator()
        check(opts, "Pause When a Window Covers It", cfg["pause_covered"],
              lambda on: self.set_option("pause_covered", bool(on)))
        check(opts, "Smooth Copies of Big Videos (4K / 60 fps)", cfg.get("optimize", True),
              lambda on: (self.set_option("optimize", bool(on)), self.apply()))
        check(opts, "Pause on Battery 🔋", cfg["pause_battery"],
              lambda on: self.set_option("pause_battery", bool(on)))

        if self.surfaces:
            menu.addSeparator()
            snap = QAction("Use Current Frame as Wallpaper 📸", menu)
            snap.triggered.connect(self.save_frame_as_wallpaper)
            menu.addAction(snap)


_manager: Optional[LiveWallpaperManager] = None


def install() -> Optional[LiveWallpaperManager]:
    """Creates the manager once per process (call after the QApplication exists)."""
    global _manager
    if _manager is None and QApplication.instance() is not None:
        try:
            _manager = LiveWallpaperManager(QApplication.instance())
        except Exception as e:
            print(f"[live_wallpaper] could not start: {e}")
            _manager = None
    return _manager


def manager() -> Optional[LiveWallpaperManager]:
    return _manager


if __name__ == "__main__":     # preview: python live_wallpaper.py [scene name | video path]
    import sys
    app = QApplication(sys.argv)
    mgr = install()
    if mgr is not None and len(sys.argv) > 1:
        arg = sys.argv[1]
        if os.path.isfile(arg):
            mgr.set_video(arg)
        elif arg in store.SCENES:
            mgr.set_scene(arg)
    elif mgr is not None and not mgr.cfg["enabled"]:
        mgr.set_enabled(True)
    sys.exit(app.exec())
