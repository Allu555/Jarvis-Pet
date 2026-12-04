"""
Desktop widgets for PixelPet.

  • ClockWidget       – a clock on the wallpaper (4 styles), optional weather line
                        and glass background, three sizes
  • NowPlayingWidget  – album art, live equalizer, seekable progress bar,
                        prev / play / next, scroll for volume; can hide itself
                        when nothing plays
  • LockClock         – a full-screen standby face: greeting, clock, date,
                        weather, battery, a big music card and rotating news
                        headlines. Opens from the tray or after the PC idles.

Animations (entrance, minute flip, headline slide, track change, equalizer)
are short, share one timer per window, redraw only the part that moves, and
stop completely when nothing is animating.
  • LockScreenArt     – puts what you're playing on the real Windows lock screen
                        by setting its picture (blurred cover + track card) and
                        puts your own picture back when the music stops.

Windows does not let apps draw on its lock screen, so changing the lock screen
picture is the only way to show music there. The original picture is backed
up first and restored when music stops, when the option is turned off, and
when the app quits.

State lives in %APPDATA%/PixelPet/desktop_widgets.json.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import (QEasingCurve, QObject, QPoint, QPointF, QPropertyAnimation,
                            QRectF, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QDesktopServices, QFont, QFontMetrics,
                           QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet"
CONFIG_FILE = DATA_DIR / "desktop_widgets.json"
LOCKSCREEN_DIR = DATA_DIR / "lockscreen"

CLOCK_STYLES: Dict[str, str] = {
    "bold": "Bold Stacked",
    "digital": "Digital",
    "analog": "Analog",
    "minimal": "Minimal",
}
SIZES: Dict[str, Tuple[str, float]] = {"small": ("Small", 0.8), "medium": ("Medium", 1.0), "large": ("Large", 1.25)}
IDLE_CHOICES = (0, 2, 5, 10, 15, 30)

DEFAULT_CONFIG = {
    # Master switch: no widget appears until the user turns widgets on from the
    # menu. The per-widget "enabled" flags below only pick which ones show then.
    "show": False,
    "use_24h": False,
    "accent": "#8b7bff",
    "size": "medium",
    "clock": {"enabled": True, "style": "bold", "pos": None, "weather": True, "glass": False},
    "music": {"enabled": True, "pos": None, "auto_hide": False},
    "lock": {"style": "digital", "idle_minutes": 0, "news": True},
    "winlock": {"enabled": False, "applied": False},
    "theme": "macos",
    # more_widgets.py
    "weather": {"enabled": True, "pos": None},
    "calendar": {"enabled": True, "pos": None},
    "system": {"enabled": True, "pos": None},
    "battery": {"enabled": False, "pos": None},
    "worldclock": {"enabled": False, "pos": None, "zones": None},
    "todos": {"enabled": False, "pos": None},
}

FONT_FAMILY = "Segoe UI Variable Display"
WEATHER_GLYPHS = {"sun": "☀", "hot": "☀", "night": "☾", "cloud": "☁", "rain": "☂",
                  "snow": "❄", "thunder": "⚡", "wind": "≋"}


# ── config ───────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        for k, v in saved.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            elif k in cfg:
                cfg[k] = v
    except (OSError, ValueError):
        pass
    if cfg["clock"].get("style") not in CLOCK_STYLES:
        cfg["clock"]["style"] = "bold"
    if cfg["lock"].get("style") not in CLOCK_STYLES:
        cfg["lock"]["style"] = "digital"
    if cfg.get("size") not in SIZES:
        cfg["size"] = "medium"
    return cfg


# ── Win32 helpers ────────────────────────────────────────────────────────────

try:
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
except Exception:          # non-Windows: widgets still draw, desktop tricks are skipped
    _user32 = None
    _kernel32 = None

_DESKTOP_CLASSES = ("WorkerW", "Progman")
HWND_TOP, HWND_BOTTOM = 0, 1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def _window_class(hwnd) -> str:
    if not _user32 or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(64)
    _user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _desktop_is_foreground() -> bool:
    if not _user32:
        return False
    return _window_class(_user32.GetForegroundWindow()) in _DESKTOP_CLASSES


def _idle_seconds() -> float:
    if not _user32:
        return 0.0
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return max(0, (_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def _fullscreen_app_in_front() -> bool:
    """True when a game or video owns the whole monitor (don't cover it)."""
    if not _user32:
        return False
    hwnd = _user32.GetForegroundWindow()
    if not hwnd or _window_class(hwnd) in _DESKTOP_CLASSES + ("Shell_TrayWnd",):
        return False
    r = wt.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(r))
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not _user32.GetMonitorInfoW(_user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def _battery() -> Optional[Tuple[int, bool]]:
    if not _kernel32:
        return None
    s = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None
    if s.BatteryFlag == 128 or s.BatteryLifePercent == 255:    # desktop PC, no battery
        return None
    return int(s.BatteryLifePercent), s.ACLineStatus == 1


def _wallpaper_path() -> str:
    if not _user32:
        return ""
    buf = ctypes.create_unicode_buffer(520)
    _user32.SystemParametersInfoW(0x0073, 520, buf, 0)      # SPI_GETDESKWALLPAPER
    return buf.value


def _set_z(widget: QWidget, top: bool):
    if not _user32:
        return
    _user32.SetWindowPos(int(widget.winId()), HWND_TOP if top else HWND_BOTTOM,
                         0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


def _greeting(now: datetime) -> str:
    h = now.hour
    if 5 <= h < 12:
        return "Good morning"
    if 12 <= h < 17:
        return "Good afternoon"
    if 17 <= h < 22:
        return "Good evening"
    return "Good night"


def _ease(t: float) -> float:
    """Ease-out cubic on 0..1 (clamped)."""
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ago(ts: float) -> str:
    if ts <= 0:
        return ""
    mins = int((time.time() - ts) / 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins}m ago"
    if mins < 48 * 60:
        return f"{mins // 60}h ago"
    return f"{mins // 1440}d ago"


def _geo_code() -> str:
    """Two-letter country from Windows region settings (e.g. "IN"), for local headlines."""
    try:
        buf = ctypes.create_unicode_buffer(16)
        if _kernel32 and _kernel32.GetUserDefaultGeoName(buf, 16) and len(buf.value) == 2 and buf.value.isalpha():
            return buf.value.upper()
    except Exception:
        pass
    return "US"


class NewsFeed(QObject):
    """Top headlines from Google News RSS for your region.

    Fetched on a background thread only when the Lock Clock opens, at most
    every 20 minutes; the request carries nothing but the country code.
    """
    updated = Signal()
    TTL_S = 20 * 60

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self._fetched = 0.0
        self._busy = False

    def refresh_if_stale(self):
        if self._busy or time.time() - self._fetched < self.TTL_S:
            return
        self._busy = True
        threading.Thread(target=self._fetch, daemon=True, name="NewsFeed").start()

    def _fetch(self):
        items = []
        try:
            geo = _geo_code()
            url = f"https://news.google.com/rss?hl=en-{geo}&gl={geo}&ceid={geo}:en"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (PixelPet desktop widget)"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                root = ET.fromstring(resp.read(2_000_000))
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                source = (it.findtext("source") or "").strip()
                if source and title.endswith(" - " + source):
                    title = title[: -len(source) - 3].strip()
                ts = 0.0
                try:
                    ts = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
                except Exception:
                    pass
                link = (it.findtext("link") or "").strip()
                if title and link.startswith("https://"):
                    items.append({"title": title, "source": source, "ts": ts, "link": link})
                if len(items) >= 12:
                    break
        except Exception:
            pass
        if items:
            self.items = items
            self._fetched = time.time()
        else:
            self._fetched = time.time() - self.TTL_S + 120      # offline: try again in 2 minutes
        self._busy = False
        self.updated.emit()           # delivered on the GUI thread (queued)


# ── painting helpers ─────────────────────────────────────────────────────────

def _font(px: float, weight: QFont.Weight = QFont.Weight.Normal, family: str = FONT_FAMILY) -> QFont:
    f = QFont(family)
    f.setPixelSize(max(1, int(px)))
    f.setWeight(weight)
    # The app turns antialiasing off globally for pixel-art pets; widgets want smooth text.
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


_INK_RATIO: Dict[Tuple[int, str], float] = {}


def _digit_ink_ratio(weight: QFont.Weight) -> float:
    """Ink height of digits per pixel of font size (cached per weight)."""
    key = (int(weight.value) if hasattr(weight, "value") else int(weight), FONT_FAMILY)
    if key not in _INK_RATIO:
        path = QPainterPath()
        path.addText(0, 0, _font(100, weight), "0123456789")
        _INK_RATIO[key] = max(0.3, path.boundingRect().height() / 100.0)
    return _INK_RATIO[key]


def _text_path(text: str, weight: QFont.Weight, ink_h: float, max_w: float) -> QPainterPath:
    """A text outline sized so digit ink is `ink_h` tall, centred on (0, 0)."""
    px = ink_h / _digit_ink_ratio(weight)
    path = QPainterPath()
    path.addText(0, 0, _font(px, weight), text)
    br = path.boundingRect()
    if br.width() > max_w > 0:
        k = max_w / br.width()
        path = QPainterPath()
        path.addText(0, 0, _font(px * k, weight), text)
        br = path.boundingRect()
    return path.translated(-br.center())


def _fill_path(p: QPainter, path: QPainterPath, at: QPointF, color: QColor, shadow: bool = True):
    moved = path.translated(at)
    if shadow:
        off = max(1.0, path.boundingRect().height() * 0.025)
        p.fillPath(moved.translated(0, off), QColor(0, 0, 0, 80))
    p.fillPath(moved, color)


def _draw_text(p: QPainter, rect: QRectF, text: str, font: QFont, color: QColor,
               align=Qt.AlignmentFlag.AlignCenter, shadow: bool = True, elide: bool = False):
    if elide:
        text = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
    p.setFont(font)
    if shadow:
        p.setPen(QColor(0, 0, 0, 90))
        p.drawText(rect.translated(0, 1.2), align, text)
    p.setPen(color)
    p.drawText(rect, align, text)


def _fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _hour_text(now: datetime, use_24h: bool, pad: bool) -> str:
    if use_24h:
        return now.strftime("%H")
    h = now.hour % 12 or 12
    return f"{h:02d}" if pad else str(h)


def _blurred(src: QImage, w: int, h: int) -> QImage:
    """Scaling down hard then back up is a cheap, good-looking blur."""
    small = src.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    small = small.scaled(12, 12, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    big = small.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    return big.copy((big.width() - w) // 2, (big.height() - h) // 2, w, h)


def paint_clock(p: QPainter, r: QRectF, style: str, now: datetime, accent: QColor,
                use_24h: bool, show_date: bool = True):
    """Draws one of the clock faces inside `r`. Shared by the widget and the Lock Clock."""
    white = QColor(255, 255, 255, 245)
    dim = QColor(255, 255, 255, 175)
    date_txt = f"{now:%A}, {now.day} {now:%B}"
    H, W = r.height(), r.width()

    if style == "bold":
        date_h = H * 0.12 if show_date else 0.0
        line_h = (H - date_h) / 2.0
        weight = QFont.Weight.Black
        hh = _text_path(_hour_text(now, use_24h, pad=True), weight, line_h * 0.80, W * 0.96)
        mm = _text_path(now.strftime("%M"), weight, line_h * 0.80, W * 0.96)
        cx = r.center().x()
        _fill_path(p, hh, QPointF(cx, r.top() + line_h * 0.52), white)
        _fill_path(p, mm, QPointF(cx, r.top() + line_h * 1.48), accent)
        if show_date:
            _draw_text(p, QRectF(r.left(), r.bottom() - date_h, W, date_h),
                       date_txt, _font(date_h * 0.55, QFont.Weight.DemiBold), dim)
        return

    if style == "analog":
        date_h = H * 0.13 if show_date else 0.0
        side = min(W, H - date_h) * 0.96
        c = QPointF(r.center().x(), r.top() + (H - date_h) / 2.0)
        rad = side / 2.0
        glow = QRadialGradient(c, rad * 1.08)
        ga = QColor(accent)
        ga.setAlpha(60)
        glow.setColorAt(0.85, ga)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, rad * 1.08, rad * 1.08)
        p.setPen(QPen(QColor(255, 255, 255, 45), max(1.0, side * 0.006)))
        p.setBrush(QColor(12, 12, 18, 170))
        p.drawEllipse(c, rad, rad)
        for i in range(60):
            a = math.radians(i * 6)
            major = i % 5 == 0
            r1 = rad * (0.80 if major else 0.87)
            r2 = rad * 0.92
            p.setPen(QPen(QColor(255, 255, 255, 220 if major else 70),
                          side * (0.016 if major else 0.006), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(c.x() + r1 * math.sin(a), c.y() - r1 * math.cos(a)),
                       QPointF(c.x() + r2 * math.sin(a), c.y() - r2 * math.cos(a)))

        def hand(angle_deg: float, length: float, width: float, color: QColor, tail: float = 0.0):
            a = math.radians(angle_deg)
            dx, dy = math.sin(a), -math.cos(a)
            p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(c.x() - dx * tail, c.y() - dy * tail),
                       QPointF(c.x() + dx * length, c.y() + dy * length))

        sec = now.second
        minute = now.minute + sec / 60.0
        hour = (now.hour % 12) + minute / 60.0
        hand(hour * 30, rad * 0.50, side * 0.034, white)
        hand(minute * 6, rad * 0.74, side * 0.022, white)
        hand(sec * 6, rad * 0.82, side * 0.008, accent, tail=rad * 0.16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(c, side * 0.025, side * 0.025)
        if show_date:
            _draw_text(p, QRectF(r.left(), r.bottom() - date_h, W, date_h),
                       date_txt, _font(date_h * 0.5, QFont.Weight.DemiBold), dim)
        return

    if style == "minimal":
        top_h, date_h = H * 0.16, (H * 0.16 if show_date else 0.0)
        mid_h = H - top_h - date_h
        _draw_text(p, QRectF(r.left(), r.top(), W, top_h), now.strftime("%A").upper(),
                   _font(top_h * 0.6, QFont.Weight.Bold), accent)
        t = f"{_hour_text(now, use_24h, pad=False)}:{now:%M}"
        path = _text_path(t, QFont.Weight.ExtraLight, mid_h * 0.66, W * 0.96)
        _fill_path(p, path, QPointF(r.center().x(), r.top() + top_h + mid_h / 2.0), white)
        if show_date:
            _draw_text(p, QRectF(r.left(), r.bottom() - date_h, W, date_h),
                       f"{now.day} {now:%B %Y}", _font(date_h * 0.5, QFont.Weight.Normal), dim)
        return

    # digital (default)
    date_h = H * 0.2 if show_date else 0.0
    body_h = H - date_h
    ink = body_h * 0.62
    main = _text_path(f"{_hour_text(now, use_24h, pad=False)}:{now:%M}", QFont.Weight.DemiBold, ink, W * 0.78)
    mb = main.boundingRect()
    sub_font = _font(ink * 0.42, QFont.Weight.Bold)
    fm = QFontMetrics(sub_font)
    ampm = "" if use_24h else now.strftime("%p")
    sub_w = max(fm.horizontalAdvance(f"{now.second:02d}"), fm.horizontalAdvance(ampm or "00"))
    gap = ink * 0.12
    total = mb.width() + gap + sub_w
    left = r.center().x() - total / 2.0
    cy = r.top() + body_h / 2.0
    _fill_path(p, main, QPointF(left + mb.width() / 2.0, cy), white)
    sx = left + mb.width() + gap
    top = cy - mb.height() / 2.0
    _draw_text(p, QRectF(sx, top - ink * 0.05, sub_w + 4, ink * 0.5), f"{now.second:02d}",
               sub_font, accent, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    if ampm:
        _draw_text(p, QRectF(sx, top + ink * 0.5, sub_w + 4, ink * 0.5), ampm,
                   sub_font, dim, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    if show_date:
        _draw_text(p, QRectF(r.left(), r.bottom() - date_h, W, date_h),
                   date_txt, _font(date_h * 0.5, QFont.Weight.DemiBold), dim)


FLIP_S = 0.5


def paint_clock_flip(p: QPainter, r: QRectF, style: str, now: datetime, prev: Optional[datetime],
                     flip_t0: float, accent: QColor, use_24h: bool):
    """paint_clock, but when the minute just changed the old time slides up and fades out
    while the new one rises in (analog just ticks)."""
    k = (time.monotonic() - flip_t0) / FLIP_S
    if prev is None or k >= 1.0 or style == "analog":
        paint_clock(p, r, style, now, accent, use_24h)
        return
    e = _ease(k)
    dy = r.height() * 0.1
    p.save()
    p.setOpacity(1.0 - e)
    p.translate(0, -dy * e)
    paint_clock(p, r, style, prev, accent, use_24h)
    p.restore()
    p.save()
    p.setOpacity(e)
    p.translate(0, dy * (1.0 - e))
    paint_clock(p, r, style, now, accent, use_24h)
    p.restore()


def _minute_key(now: datetime) -> Tuple[int, int, int]:
    return now.day, now.hour, now.minute


def _draw_media_icon(p: QPainter, kind: str, rect: QRectF, color: QColor):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    s = rect.height()
    cx, cy = rect.center().x(), rect.center().y()
    if kind == "pause":
        bw, bh = s * 0.2, s * 0.62
        p.drawRoundedRect(QRectF(cx - bw * 1.35, cy - bh / 2, bw, bh), bw * 0.3, bw * 0.3)
        p.drawRoundedRect(QRectF(cx + bw * 0.35, cy - bh / 2, bw, bh), bw * 0.3, bw * 0.3)
        return

    def tri(x0: float, direction: int, w: float, h: float):
        path = QPainterPath()
        path.moveTo(x0, cy - h / 2)
        path.lineTo(x0 + direction * w, cy)
        path.lineTo(x0, cy + h / 2)
        path.closeSubpath()
        p.drawPath(path)

    if kind == "play":
        tri(cx - s * 0.24, 1, s * 0.56, s * 0.64)
    elif kind == "next":
        tri(cx - s * 0.34, 1, s * 0.46, s * 0.52)
        p.drawRoundedRect(QRectF(cx + s * 0.14, cy - s * 0.26, s * 0.12, s * 0.52), 1.5, 1.5)
    elif kind == "prev":
        tri(cx + s * 0.34, -1, s * 0.46, s * 0.52)
        p.drawRoundedRect(QRectF(cx - s * 0.26, cy - s * 0.26, s * 0.12, s * 0.52), 1.5, 1.5)


def _draw_eq(p: QPainter, rect: QRectF, color: QColor, playing: bool):
    """Four little bouncing bars (flat when paused)."""
    t = time.monotonic()
    n = 4
    bw = rect.width() / (n * 1.8)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    for i in range(n):
        if playing:
            k = 0.35 + 0.65 * abs(math.sin(t * (3.1 + i * 1.7) + i * 1.3))
        else:
            k = 0.22
        bh = rect.height() * k
        x = rect.left() + i * bw * 1.8
        p.drawRoundedRect(QRectF(x, rect.bottom() - bh, bw, bh), bw / 2, bw / 2)


# ── shared state: music + weather ────────────────────────────────────────────

class MediaModel(QObject):
    """Polls MediaService only while something that shows music needs it."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._svc = None
        self.info = None
        self.art: Optional[QPixmap] = None
        self.art_image: Optional[QImage] = None
        self.accent: Optional[QColor] = None
        self._art_key = ""
        self._users = 0
        self._last_track = ""
        self.track_t0 = 0.0           # monotonic time of the last track change (for slide-in)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)

    def service(self):
        if self._svc is None:
            try:
                from media_service import MediaService
                self._svc = MediaService.get_instance()
            except Exception:
                self._svc = False
        return self._svc or None

    def acquire(self):
        self._users += 1
        if self._users == 1:
            self.refresh()

    def release(self):
        self._users = max(0, self._users - 1)
        if self._users == 0:
            self._timer.stop()

    @property
    def art_key(self) -> str:
        return self._art_key

    @property
    def has_media(self) -> bool:
        return bool(self.info is not None and self.info.has_media)

    @property
    def playing(self) -> bool:
        return bool(self.has_media and self.info.is_playing)

    @property
    def track_key(self) -> str:
        if not self.has_media:
            return ""
        return f"{self.info.title}|{self.info.artist}|{self._art_key}"

    def progress(self) -> Tuple[float, float]:
        if not self.has_media:
            return 0.0, 0.0
        return self.info.current_position(), self.info.duration_sec

    def refresh(self):
        svc = self.service()
        info = svc.current_info if svc else None
        self.info = info
        key = ""
        if info is not None and info.has_media and info.thumbnail_bytes:
            key = f"{info.title}|{info.artist}|{len(info.thumbnail_bytes)}"
        if key != self._art_key:
            self._art_key = key
            self.art, self.art_image, self.accent = None, None, None
            if key:
                img = QImage.fromData(info.thumbnail_bytes)
                if not img.isNull():
                    self.art_image = img
                    self.art = QPixmap.fromImage(img.scaled(
                        320, 320, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation))
                    avg = img.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
                    h, s, l, _ = avg.getHslF()
                    self.accent = QColor.fromHslF(max(0.0, h), max(0.45, s), min(0.66, max(0.52, l)))
        tk = self.track_key
        if tk != self._last_track:
            if self._last_track and tk:
                self.track_t0 = time.monotonic()
            self._last_track = tk
        if self._users:
            self._timer.start(1000 if self.playing else 2500)
        self.changed.emit()

    def command(self, which: str):
        svc = self.service()
        if not svc:
            return
        try:
            {"play": svc.toggle_play_pause, "next": svc.skip_next, "prev": svc.skip_previous}[which]()
        except Exception:
            pass
        QTimer.singleShot(350, self.refresh)
        QTimer.singleShot(1200, self.refresh)

    def seek(self, frac: float):
        svc = self.service()
        _, dur = self.progress()
        if svc and dur > 0:
            try:
                svc.seek_to(max(0.0, min(1.0, frac)) * dur)
            except Exception:
                pass
            QTimer.singleShot(400, self.refresh)

    def volume(self, up: bool):
        svc = self.service()
        if svc:
            try:
                svc.volume_up() if up else svc.volume_down()
            except Exception:
                pass


class WeatherModel:
    """Reads the shared WeatherService; returns nothing until real weather has arrived."""

    def __init__(self):
        self._svc = None

    def info(self):
        """The current WeatherInfo, or None until real data has arrived."""
        self.text()
        if not self._svc:
            return None
        w = self._svc.current_weather
        if w is None or (w.temp_c == 24 and w.condition == "Clear Sky" and w.humidity == "60%"):
            return None
        return w

    def text(self) -> str:
        if self._svc is None:
            try:
                from weather_service import WeatherService
                self._svc = WeatherService.get_instance()
                try:
                    from settings import Settings
                    loc = Settings().weather_location
                    if loc:
                        self._svc.set_location(loc)
                except Exception:
                    pass
            except Exception:
                self._svc = False
        if not self._svc:
            return ""
        w = self._svc.current_weather
        if w is None or (w.temp_c == 24 and w.condition == "Clear Sky" and w.humidity == "60%"):
            return ""        # still the built-in placeholder, not real data
        glyph = WEATHER_GLYPHS.get(getattr(w, "icon_type", ""), "")
        return f"{glyph}  {w.temp_c}°  {w.condition}".strip()


def paint_media_card(p: QPainter, r: QRectF, model: MediaModel, accent: QColor,
                     hover: str = "", large: bool = False, glass: bool = True) -> Dict[str, QRectF]:
    """Draws the now-playing card; returns hit rects for prev / play / next / seek."""
    h = r.height()
    rad = h * 0.16
    a = model.accent or accent
    if glass:
        p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        p.setBrush(QColor(255, 255, 255, 22) if large else QColor(16, 16, 22, 222))
        p.drawRoundedRect(r, rad, rad)
        g = QLinearGradient(r.topLeft(), r.topRight())
        tint = QColor(a)
        tint.setAlpha(80 if large else 70)
        g.setColorAt(0.0, tint)
        g.setColorAt(0.7, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, rad, rad)

    pad = h * 0.13
    art_r = QRectF(r.left() + pad, r.top() + pad, h - 2 * pad, h - 2 * pad)
    intro = _ease((time.monotonic() - model.track_t0) / 0.45)     # 1.0 when no change is animating
    if model.playing:                         # soft glow in the album colour that slowly breathes
        glow = QRadialGradient(art_r.center(), art_r.width() * 0.85)
        gc = QColor(a)
        gc.setAlpha(int(85 + 45 * (0.5 + 0.5 * math.sin(time.monotonic() * 1.6))))
        glow.setColorAt(0.55, gc)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(art_r.center(), art_r.width() * 0.85, art_r.width() * 0.85)
    clip = QPainterPath()
    if intro < 1.0:                           # new cover pops in from slightly smaller
        s = 0.86 + 0.14 * intro
        art_draw = QRectF(art_r.center().x() - art_r.width() * s / 2, art_r.center().y() - art_r.height() * s / 2,
                          art_r.width() * s, art_r.height() * s)
    else:
        art_draw = art_r
    clip.addRoundedRect(art_draw, h * 0.1, h * 0.1)
    p.save()
    p.setOpacity(0.35 + 0.65 * intro)
    p.setClipPath(clip)
    if model.art is not None:
        src = QRectF(model.art.rect())
        side = min(src.width(), src.height())
        p.drawPixmap(art_draw, model.art, QRectF((src.width() - side) / 2, (src.height() - side) / 2, side, side))
    else:
        g = QLinearGradient(art_draw.topLeft(), art_draw.bottomRight())
        g.setColorAt(0, a)
        g.setColorAt(1, QColor(a).darker(260))
        p.fillRect(art_draw, g)
        _draw_text(p, art_draw, "♪", _font(art_draw.height() * 0.5, QFont.Weight.Bold, "Segoe UI Symbol"),
                   QColor(255, 255, 255, 220), shadow=False)
    p.restore()

    tx = art_r.right() + pad * 0.95
    tw = r.right() - pad - tx
    info = model.info if model.has_media else None
    app = (info.app_name or "Media") if info else "Music"
    title = info.display_title() if info else "Not playing"
    artist = info.display_artist() if info else "Play something to see it here"

    eq_w = h * 0.1
    if info:
        _draw_eq(p, QRectF(r.right() - pad - eq_w, r.top() + h * 0.12, eq_w, h * 0.1), a, model.playing)
    label = ("NOW PLAYING · " if model.playing else "PAUSED · ") + app.upper() if info else "MUSIC"
    p.save()                                  # title block slides in from the right on a new track
    p.setOpacity(intro)
    p.translate((1.0 - intro) * h * 0.3, 0)
    _draw_text(p, QRectF(tx, r.top() + h * 0.11, tw - eq_w - 6, h * 0.12), label,
               _font(h * 0.072, QFont.Weight.Bold, "Segoe UI"), a,
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
    _draw_text(p, QRectF(tx, r.top() + h * 0.24, tw, h * 0.18), title,
               _font(h * 0.13, QFont.Weight.Bold, "Segoe UI"), QColor(255, 255, 255, 245),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
    _draw_text(p, QRectF(tx, r.top() + h * 0.41, tw, h * 0.14), artist,
               _font(h * 0.1, QFont.Weight.Normal, "Segoe UI"), QColor(255, 255, 255, 170),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
    p.restore()

    pos, dur = model.progress()
    seek_hover = hover == "seek"
    bar_y = r.top() + h * 0.6
    bh = max(2.0, h * (0.035 if seek_hover else 0.025))
    bar = QRectF(tx, bar_y - (bh - max(2.0, h * 0.025)) / 2, tw, bh)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 40))
    p.drawRoundedRect(bar, bh / 2, bh / 2)
    if dur > 0:
        frac = min(1.0, pos / dur)
        done = QRectF(bar.left(), bar.top(), bar.width() * frac, bh)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(done, bh / 2, bh / 2)
        if seek_hover:
            p.drawEllipse(QPointF(done.right(), bar.center().y()), bh * 1.6, bh * 1.6)
    btn_cy = r.top() + h * 0.79
    if large and dur > 0:
        tf = _font(h * 0.07, QFont.Weight.DemiBold, "Segoe UI")
        tr = QRectF(tx, bar.bottom() + h * 0.02, tw, h * 0.09)
        _draw_text(p, tr, _fmt_time(pos), tf, QColor(255, 255, 255, 150),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        _draw_text(p, tr, "-" + _fmt_time(dur - pos), tf, QColor(255, 255, 255, 150),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        btn_cy = r.top() + h * 0.84

    bs = h * 0.2
    cx = tx + tw / 2.0
    step = h * 0.38
    rects = {
        "prev": QRectF(cx - step - bs / 2, btn_cy - bs / 2, bs, bs),
        "play": QRectF(cx - bs * 0.65, btn_cy - bs * 0.65, bs * 1.3, bs * 1.3),
        "next": QRectF(cx + step - bs / 2, btn_cy - bs / 2, bs, bs),
    }
    for name, br in rects.items():
        if hover == name:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawEllipse(br.center(), br.width() * 0.85, br.height() * 0.85)
        kind = ("pause" if model.playing else "play") if name == "play" else name
        _draw_media_icon(p, kind, br, QColor(255, 255, 255, 240))
    if dur > 0:
        rects["seek"] = QRectF(bar.left(), bar.center().y() - h * 0.06, bar.width(), h * 0.12)
    return rects


def _seek_frac(rects: Dict[str, QRectF], pos: QPointF) -> float:
    r = rects.get("seek")
    if r is None or r.width() <= 0:
        return 0.0
    return (pos.x() - r.left()) / r.width()


# ── desktop widgets ──────────────────────────────────────────────────────────

class _DesktopWidget(QWidget):
    """Frameless, wallpaper-level widget you can drag around; right-click for options."""
    KEY = ""

    def __init__(self, manager: "DesktopWidgetManager"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnBottomHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self._mgr = manager
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self._press: Optional[QPoint] = None
        self._press_pos: Optional[QPoint] = None
        self._dragged = False
        self._appear = QPropertyAnimation(self, b"windowOpacity", self)
        self._appear.setDuration(380)
        self._appear.setEasingCurve(QEasingCurve.Type.OutCubic)

    def showEvent(self, e):
        super().showEvent(e)
        if not e.spontaneous():               # our own show(), not Windows restoring it
            self._appear.stop()
            self.setWindowOpacity(0.0)
            self._appear.setStartValue(0.0)
            self._appear.setEndValue(1.0)
            self._appear.start()

    @property
    def scale(self) -> float:
        return SIZES[self._mgr.cfg["size"]][1]

    def default_pos(self) -> QPoint:
        raise NotImplementedError

    def place(self):
        pos = self._mgr.cfg[self.KEY].get("pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            pt = QPoint(int(pos[0]), int(pos[1]))
            if QGuiApplication.screenAt(pt + QPoint(20, 20)) is not None:
                self.move(pt)
                return
        self.move(self.default_pos())

    def apply_size(self):
        pass

    # dragging (anything moved less than a few px counts as a click)
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.globalPosition().toPoint()
            self._press_pos = self.pos()
            self._dragged = False

    def mouseMoveEvent(self, e):
        if self._press is not None and self.can_drag_from(e.position()):
            delta = e.globalPosition().toPoint() - self._press
            if self._dragged or delta.manhattanLength() > 5:
                self._dragged = True
                self.move(self._press_pos + delta)

    def can_drag_from(self, pos: QPointF) -> bool:
        return True

    def mouseReleaseEvent(self, e):
        if self._press is None:
            return
        if self._dragged:
            self._mgr.cfg[self.KEY]["pos"] = [self.x(), self.y()]
            self._mgr.save()
        else:
            self.clicked(e.position())
        self._press = None
        self._dragged = False

    def clicked(self, pos: QPointF):
        pass

    def contextMenuEvent(self, e):
        menu = QMenu(self)
        self._mgr.populate_menu(menu)
        menu.exec(e.globalPos())

    def paint_hit_area(self, p: QPainter):
        # Fully transparent pixels are click-through on Windows; alpha 1 keeps the whole widget draggable.
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))


class ClockWidget(_DesktopWidget):
    KEY = "clock"
    BASE = {"bold": (240, 270), "digital": (380, 160), "analog": (240, 275), "minimal": (380, 170)}

    def __init__(self, manager):
        super().__init__(manager)
        self._last_paint_key = None
        self._minute = None
        self._prev: Optional[datetime] = None
        self._flip_t0 = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._flip_timer = QTimer(self)           # ~30 fps for half a second, once a minute
        self._flip_timer.timeout.connect(self._flip_frame)
        self.apply_size()

    @property
    def style(self) -> str:
        return self._mgr.cfg["clock"]["style"]

    @property
    def show_weather(self) -> bool:
        return bool(self._mgr.cfg["clock"].get("weather"))

    def apply_size(self):
        w, h = self.BASE.get(self.style, self.BASE["bold"])
        if self.show_weather:
            h += 30
        if self._mgr.cfg["clock"].get("glass"):
            w, h = w + 24, h + 20
        k = self.scale
        self.setFixedSize(int(w * k), int(h * k))
        self.update()

    def default_pos(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(g.right() - self.width() - 40, g.top() + 70)

    def _tick(self):
        now = datetime.now()
        mk = _minute_key(now)
        if self._minute is not None and mk != self._minute and self.style != "analog":
            self._prev = now - timedelta(minutes=1)
            self._flip_t0 = time.monotonic()
            self._flip_timer.start(33)
        self._minute = mk
        needs_seconds = self.style in ("digital", "analog")
        key = (now.second if needs_seconds else now.minute, now.minute, self.style)
        if key != self._last_paint_key:
            self.update()

    def _flip_frame(self):
        self.update()
        if time.monotonic() - self._flip_t0 > FLIP_S:
            self._flip_timer.stop()

    def showEvent(self, e):
        self._timer.start(1000)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        self._flip_timer.stop()
        super().hideEvent(e)

    def clicked(self, pos):
        self._mgr.cycle_clock_style()

    def paintEvent(self, e):
        now = datetime.now()
        self._last_paint_key = (now.second if self.style in ("digital", "analog") else now.minute,
                                now.minute, self.style)
        k = self.scale
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.paint_hit_area(p)
        r = QRectF(self.rect()).adjusted(8 * k, 8 * k, -8 * k, -8 * k)
        if self._mgr.cfg["clock"].get("glass"):
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            p.setBrush(QColor(14, 14, 20, 165))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 26 * k, 26 * k)
            r = r.adjusted(12 * k, 10 * k, -12 * k, -10 * k)
        if self.show_weather:
            wr = QRectF(r.left(), r.bottom() - 26 * k, r.width(), 26 * k)
            r = r.adjusted(0, 0, 0, -30 * k)
            txt = self._mgr.weather.text()
            if txt:
                _draw_text(p, wr, txt, _font(15 * k, QFont.Weight.DemiBold, "Segoe UI"), QColor(255, 255, 255, 200))
        paint_clock_flip(p, r, self.style, now, self._prev, self._flip_t0, self._mgr.accent, self._mgr.cfg["use_24h"])
        p.end()


class NowPlayingWidget(_DesktopWidget):
    KEY = "music"

    def __init__(self, manager):
        super().__init__(manager)
        self._hover = ""
        self._btns: Dict[str, QRectF] = {}
        self._anim = QTimer(self)                  # equalizer / track-change frames
        self._anim.timeout.connect(self._frame)
        manager.media.changed.connect(self._media_changed)
        self.apply_size()

    def apply_size(self):
        k = self.scale
        self.setFixedSize(int(380 * k), int(128 * k))
        self.update()

    def default_pos(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        clock = self._mgr.clock
        y = (clock.y() + clock.height() + 16) if clock is not None and clock.isVisible() else g.top() + 360
        return QPoint(g.right() - self.width() - 40, y)

    def _media_changed(self):
        self._schedule()
        self.update()

    def _schedule(self):
        """16 ms while a new track slides in; the equalizer only moves while the mouse is
        over the widget (a see-through desktop window is costly to redraw all day)."""
        m = self._mgr.media
        if not self.isVisible():
            self._anim.stop()
        elif time.monotonic() - m.track_t0 < 0.5:
            self._anim.start(16)
        elif m.playing and self.underMouse():
            if self._anim.interval() != 200 or not self._anim.isActive():
                self._anim.start(200)
        else:
            self._anim.stop()

    def _frame(self):
        m = self._mgr.media
        if time.monotonic() - m.track_t0 < 0.5:
            self.update()
        else:
            # Only the cover glow and the equalizer move: redraw just those two spots.
            h = self.height()
            self.update(0, 0, h, h)
            self.update(self.width() - int(h * 0.3), 0, int(h * 0.3), int(h * 0.3))
        self._schedule()

    def showEvent(self, e):
        super().showEvent(e)
        self._media_changed()

    def hideEvent(self, e):
        self._anim.stop()
        super().hideEvent(e)

    def _hit(self, pos: QPointF) -> str:
        for name, r in self._btns.items():
            if r.adjusted(-6, -6, 6, 6).contains(pos):
                return name
        return ""

    def can_drag_from(self, pos: QPointF) -> bool:
        return self._hit(pos) != "seek"

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        hv = "" if self._dragged else self._hit(e.position())
        if hv != self._hover:
            self._hover = hv
            self.setCursor(Qt.CursorShape.PointingHandCursor if hv else Qt.CursorShape.ArrowCursor)
            self.update()

    def enterEvent(self, e):
        self._schedule()

    def leaveEvent(self, e):
        if self._hover:
            self._hover = ""
            self.update()
        QTimer.singleShot(0, self._schedule)

    def wheelEvent(self, e):
        self._mgr.media.volume(e.angleDelta().y() > 0)

    def clicked(self, pos):
        btn = self._hit(pos)
        if btn == "seek":
            self._mgr.media.seek(_seek_frac(self._btns, pos))
        elif btn:
            self._mgr.media.command(btn)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        self._btns = paint_media_card(p, QRectF(self.rect()).adjusted(2, 2, -2, -2),
                                      self._mgr.media, self._mgr.accent, self._hover)
        p.end()


# ── Lock Clock (full-screen standby face) ────────────────────────────────────

class LockClock(QWidget):
    """Full-screen standby face. Every animation is short and only redraws what moves:
    entrance (~1 s), minute flip (0.5 s once a minute), headline slide (0.5 s every 9 s),
    background crossfade on a new song, and the equalizer while music plays."""
    FADE_S = 0.7          # background crossfade
    INTRO_S = 1.0         # staggered entrance
    NEWS_S = 0.5          # headline slide
    NEWS_EVERY_MS = 9000

    def __init__(self, manager: "DesktopWidgetManager"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self._mgr = manager
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._bg: Optional[QPixmap] = None
        self._bg_old: Optional[QPixmap] = None
        self._bg_key = None
        self._fade_t0 = 0.0
        self._intro_t0 = 0.0
        self._minute = None
        self._prev: Optional[datetime] = None
        self._flip_t0 = 0.0
        self._news_idx = 0
        self._news_prev = -1
        self._news_t0 = 0.0
        self._news_rect = QRectF()
        self._btns: Dict[str, QRectF] = {}
        self._card = QRectF()
        self._clock_rect = QRectF()
        self._hover = ""
        self._closing = False
        self._timer = QTimer(self)               # clock: once a second
        self._timer.timeout.connect(self._tick)
        self._anim = QTimer(self)                # all short animations share one timer
        self._anim.timeout.connect(self._anim_frame)
        self._news_timer = QTimer(self)
        self._news_timer.timeout.connect(self._next_headline)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(260)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self._fade_done)
        manager.media.changed.connect(self._media_changed)
        manager.news.updated.connect(self._news_updated)

    @property
    def news_on(self) -> bool:
        return bool(self._mgr.cfg["lock"].get("news", True))

    def open(self):
        if self.isVisible() and not self._closing:
            return
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._bg_key = None
        self._bg_old = None
        self._closing = False
        self._minute = None
        self._intro_t0 = time.monotonic()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        if self.news_on:
            self._mgr.news.refresh_if_stale()
            self._news_updated()
        self._kick(16)

    def dismiss(self):
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _fade_done(self):
        if self._closing:
            self.hide()
            self._closing = False
            self._bg = self._bg_old = None        # free the full-screen backgrounds while hidden

    def showEvent(self, e):
        self._mgr.media.acquire()
        self._timer.start(1000)
        super().showEvent(e)
        self._media_changed()

    def hideEvent(self, e):
        self._mgr.media.release()
        self._timer.stop()
        self._anim.stop()
        self._news_timer.stop()
        super().hideEvent(e)

    # timing
    def _kick(self, interval: int):
        if not self._anim.isActive() or self._anim.interval() > interval:
            self._anim.start(interval)

    def _tick(self):
        now = datetime.now()
        mk = _minute_key(now)
        if self._minute is not None and mk != self._minute:
            self._prev = now - timedelta(minutes=1)
            self._flip_t0 = time.monotonic()
            self._kick(33)
        self._minute = mk
        self.update(self._clock_rect.toAlignedRect().adjusted(-60, -60, 60, 60))
        self.update(0, 0, self.width(), 80)                      # greeting / battery

    def _media_changed(self):
        if not self.isVisible():
            return
        if time.monotonic() - self._mgr.media.track_t0 < 0.5:
            self._kick(16)
        elif self._mgr.media.playing:
            self._kick(120)
        self.update()

    def _news_updated(self):
        if not self.isVisible():
            return
        items = self._mgr.news.items if self.news_on else []
        if items and not self._news_timer.isActive():
            self._news_timer.start(self.NEWS_EVERY_MS)
        self._news_idx %= max(1, len(items))
        self.update()

    def _next_headline(self):
        items = self._mgr.news.items
        if len(items) < 2 or self._news_rect.contains(QPointF(self.mapFromGlobal(QCursor.pos()))):
            return                                # hold still while the mouse is on it
        self._news_prev = self._news_idx
        self._news_idx = (self._news_idx + 1) % len(items)
        self._news_t0 = time.monotonic()
        self._kick(16)

    def _anim_frame(self):
        t = time.monotonic()
        if t - self._intro_t0 < self.INTRO_S or (self._bg_old is not None and t - self._fade_t0 < self.FADE_S):
            self.update()                         # full-screen frames only for these ~1 s moments
            return
        busy = False
        pad = 12
        if t - self._flip_t0 < FLIP_S:
            self.update(self._clock_rect.toAlignedRect().adjusted(-60, -60, 60, 60))
            busy = True
        if t - self._news_t0 < self.NEWS_S:
            self.update(self._news_rect.toAlignedRect().adjusted(-pad, -pad, pad, pad))
            busy = True
        if t - self._mgr.media.track_t0 < 0.5:
            self.update(self._card.toAlignedRect().adjusted(-60, -60, 60, 60))
            busy = True
        if busy:
            if self._anim.interval() > 33:
                self._anim.setInterval(33)
            return
        if self._mgr.media.playing:
            if self._anim.interval() != 120:
                self._anim.setInterval(120)
            self.update(self._card.toAlignedRect().adjusted(-60, -60, 60, 60))
        else:
            self._anim.stop()

    # input: buttons act, the clock cycles styles, the headline opens, anything else dismisses
    def _hit(self, pos: QPointF) -> str:
        for name, r in self._btns.items():
            if r.adjusted(-10, -10, 10, 10).contains(pos):
                return name
        if self._news_rect.contains(pos) and self._mgr.news.items and self.news_on:
            return "news"
        return ""

    def mouseMoveEvent(self, e):
        hv = self._hit(e.position())
        if hv != self._hover:
            self._hover = hv
            self.setCursor(Qt.CursorShape.PointingHandCursor if hv else Qt.CursorShape.ArrowCursor)
            self.update(self._card.toAlignedRect().adjusted(-4, -4, 4, 4))
            self.update(self._news_rect.toAlignedRect().adjusted(-12, -12, 12, 12))

    def mouseReleaseEvent(self, e):
        btn = self._hit(e.position())
        if btn == "seek":
            self._mgr.media.seek(_seek_frac(self._btns, e.position()))
        elif btn == "news":
            items = self._mgr.news.items
            if items:
                QDesktopServices.openUrl(QUrl(items[self._news_idx % len(items)]["link"]))
                self.dismiss()
        elif btn:
            self._mgr.media.command(btn)
        elif self._clock_rect.contains(e.position()):
            self._mgr.cycle_lock_style()
            self._prev = None
            self.update()
        elif not self._card.contains(e.position()):
            self.dismiss()

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Space, Qt.Key.Key_MediaPlay, Qt.Key.Key_MediaTogglePlayPause):
            self._mgr.media.command("play")
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_MediaPrevious):
            self._mgr.media.command("prev")
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_MediaNext):
            self._mgr.media.command("next")
        elif k == Qt.Key.Key_Up:
            self._mgr.media.volume(True)
        elif k == Qt.Key.Key_Down:
            self._mgr.media.volume(False)
        elif k == Qt.Key.Key_N:
            self._next_headline()
        else:
            self.dismiss()

    def wheelEvent(self, e):
        if self._card.contains(e.position()):
            self._mgr.media.volume(e.angleDelta().y() > 0)
        else:
            self.dismiss()

    # drawing
    def _background(self) -> QPixmap:
        """Blurred album art while music plays, else the blurred wallpaper; crossfades on change."""
        m = self._mgr.media
        key = (self.width(), self.height(), m.art_key if m.art_image is not None else "")
        if self._bg is not None and key == self._bg_key:
            return self._bg
        src = m.art_image
        if src is None:
            path = _wallpaper_path()
            if path and os.path.exists(path):
                img = QImage(path)
                src = None if img.isNull() else img
        out = QPixmap(self.size())
        out.fill(QColor(8, 8, 12))
        p = QPainter(out)
        if src is not None:
            p.drawImage(0, 0, _blurred(src, out.width(), out.height()))
        g = QLinearGradient(0, 0, 0, out.height())
        g.setColorAt(0.0, QColor(0, 0, 0, 120))
        g.setColorAt(0.5, QColor(0, 0, 0, 90))
        g.setColorAt(1.0, QColor(0, 0, 0, 200))
        p.fillRect(out.rect(), g)
        vig = QRadialGradient(QPointF(out.width() / 2, out.height() / 2), max(out.width(), out.height()) * 0.7)
        vig.setColorAt(0.6, QColor(0, 0, 0, 0))
        vig.setColorAt(1.0, QColor(0, 0, 0, 120))
        p.fillRect(out.rect(), vig)
        p.end()
        if self._bg is not None and self.isVisible():
            self._bg_old = self._bg
            self._fade_t0 = time.monotonic()
            self._kick(16)
        self._bg, self._bg_key = out, key
        return out

    def _stage(self, p: QPainter, delay: float) -> bool:
        """Entrance: each block fades in and rises 40 px, a little after the one above it.
        Returns False when the block is still fully hidden."""
        e = _ease((time.monotonic() - self._intro_t0 - delay) / 0.55)
        p.setOpacity(e)
        p.translate(0, 40 * (1.0 - e))
        return e > 0.0

    def _paint_news(self, p: QPainter, r: QRectF, accent: QColor):
        items = self._mgr.news.items
        p.setPen(QPen(QColor(255, 255, 255, 34 if self._hover == "news" else 20), 1.0))
        p.setBrush(QColor(255, 255, 255, 26 if self._hover == "news" else 14))
        p.drawRoundedRect(r, 18, 18)
        inner = r.adjusted(22, 12, -22, -12)
        if not items:
            _draw_text(p, inner, "Loading headlines…" if self._mgr.news._busy else "Headlines will show when you're online",
                       _font(15, QFont.Weight.Normal, "Segoe UI"), QColor(255, 255, 255, 130),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False)
            return

        def block(idx: int, opacity: float, dy: float):
            it = items[idx % len(items)]
            meta = "TOP STORIES"
            if it.get("source"):
                meta += "  ·  " + it["source"].upper()
            ago = _ago(it.get("ts", 0))
            if ago:
                meta += "  ·  " + ago.upper()
            p.save()
            p.setOpacity(p.opacity() * opacity)
            p.translate(0, dy)
            _draw_text(p, QRectF(inner.left(), inner.top(), inner.width() - 80, 18), meta,
                       _font(11, QFont.Weight.Bold, "Segoe UI"), accent,
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
            _draw_text(p, QRectF(inner.left(), inner.top() + 20, inner.width(), inner.height() - 20), it["title"],
                       _font(18, QFont.Weight.DemiBold, "Segoe UI"), QColor(255, 255, 255, 235),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
            p.restore()

        p.save()
        p.setClipRect(r)
        k = (time.monotonic() - self._news_t0) / self.NEWS_S
        if 0 <= self._news_prev and k < 1.0:
            e = _ease(k)
            block(self._news_prev, 1.0 - e, -r.height() * 0.5 * e)
            block(self._news_idx, e, r.height() * 0.5 * (1.0 - e))
        else:
            block(self._news_idx, 1.0, 0)
        p.restore()

        # position dots
        n = min(len(items), 12)
        dx = 9
        x0 = inner.right() - (n - 1) * dx
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n):
            on = i == self._news_idx % n
            p.setBrush(QColor(255, 255, 255, 220 if on else 60))
            p.drawEllipse(QPointF(x0 + i * dx, inner.top() + 9), 3.0 if on else 2.2, 3.0 if on else 2.2)

    def paintEvent(self, e):
        W, H = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        bg = self._background()
        t = (time.monotonic() - self._fade_t0) / self.FADE_S
        if self._bg_old is not None and t < 1.0:
            p.drawPixmap(0, 0, self._bg_old)
            p.setOpacity(max(0.0, t))
            p.drawPixmap(0, 0, bg)
            p.setOpacity(1.0)
        else:
            self._bg_old = None
            p.drawPixmap(0, 0, bg)
        accent = self._mgr.media.accent or self._mgr.accent
        style = self._mgr.cfg["lock"]["style"]
        now = datetime.now()
        news = self.news_on

        # status line: greeting left, battery right
        p.save()
        if self._stage(p, 0.0):
            status_font = _font(17, QFont.Weight.DemiBold, "Segoe UI")
            _draw_text(p, QRectF(36, 24, W / 2, 30), _greeting(now), status_font, QColor(255, 255, 255, 210),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            bat = _battery()
            if bat:
                pct, charging = bat
                _draw_text(p, QRectF(W - 236, 24, 200, 30), f"{pct}%{'  ⚡' if charging else ''}", status_font,
                           QColor(255, 255, 255, 210), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        p.restore()

        # clock
        cw = min(W * 0.62, 760 if style in ("digital", "minimal") else 440)
        ch = H * ((0.36 if news else 0.40) if style in ("bold", "analog") else 0.28)
        self._clock_rect = QRectF((W - cw) / 2, H * (0.07 if news else 0.09), cw, ch)
        p.save()
        if self._stage(p, 0.08):
            paint_clock_flip(p, self._clock_rect, style, now, self._prev, self._flip_t0,
                             accent, self._mgr.cfg["use_24h"])
        p.restore()

        # weather
        y = self._clock_rect.bottom() + H * 0.01
        weather = self._mgr.weather.text()
        if weather:
            p.save()
            if self._stage(p, 0.18):
                _draw_text(p, QRectF(0, y, W, 34), weather, _font(20, QFont.Weight.DemiBold, "Segoe UI"),
                           QColor(255, 255, 255, 200))
            p.restore()
            y += 34

        # music card
        card_h = max(150.0, min(185.0, H * 0.17))
        card_w = min(W * 0.82, card_h * 3.9)
        self._card = QRectF((W - card_w) / 2, y + H * 0.04, card_w, card_h)
        p.save()
        if self._stage(p, 0.26):
            self._btns = paint_media_card(p, self._card, self._mgr.media, accent, self._hover, large=True)
        p.restore()

        # headlines
        if news:
            self._news_rect = QRectF(self._card.left(), self._card.bottom() + H * 0.03, card_w, 74)
            p.save()
            if self._stage(p, 0.34):
                self._paint_news(p, self._news_rect, accent)
            p.restore()
        else:
            self._news_rect = QRectF()

        p.save()
        if self._stage(p, 0.42):
            _draw_text(p, QRectF(0, H - 64, W, 30),
                       "Space play/pause  ·  ← → skip  ·  ↑ ↓ volume  ·  N next headline  ·  "
                       "tap the clock for a new style  ·  click anywhere else to close",
                       _font(13, QFont.Weight.Normal, "Segoe UI"), QColor(255, 255, 255, 110))
        p.restore()
        p.end()


# ── Windows lock screen picture ──────────────────────────────────────────────

def _run_winrt(coro_factory, timeout: float = 8.0) -> bool:
    """Runs a WinRT coroutine on its own thread (the Qt thread is STA) and waits for it."""
    result = {"ok": False}

    def worker():
        try:
            asyncio.run(coro_factory())
            result["ok"] = True
        except Exception as e:
            result["err"] = e

    t = threading.Thread(target=worker, daemon=True, name="LockScreenArt")
    t.start()
    t.join(timeout)
    if "err" in result:
        print(f"[desktop_widgets] lock screen: {result['err']}")
    return result["ok"]


async def _ls_set_file(path: str):
    from winsdk.windows.storage import StorageFile
    from winsdk.windows.system.userprofile import LockScreen
    f = await StorageFile.get_file_from_path_async(path)
    await LockScreen.set_image_file_async(f)


async def _ls_backup(path: str):
    from winsdk.windows.storage.streams import Buffer, InputStreamOptions
    from winsdk.windows.system.userprofile import LockScreen
    s = LockScreen.get_image_stream()
    if s is None or not s.size:
        raise RuntimeError("no current lock screen image")
    buf = Buffer(s.size)
    r = await s.read_async(buf, s.size, InputStreamOptions.NONE)
    data = bytes(memoryview(r))
    with open(path, "wb") as f:
        f.write(data)


class LockScreenArt(QObject):
    """Shows the current song on the Windows lock screen by swapping its picture."""
    RESTORE_AFTER_MS = 90_000          # put the user's picture back this long after music stops

    def __init__(self, manager: "DesktopWidgetManager"):
        super().__init__(manager)
        self._mgr = manager
        self._key = ""
        self._flip = 0
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self._apply)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self.restore)
        manager.media.changed.connect(self._on_media)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.restore)
        if self.enabled:
            manager.media.acquire()
        elif self.applied:
            QTimer.singleShot(2000, self.restore)      # left over from a crash: put the picture back

    @property
    def cfg(self) -> dict:
        return self._mgr.cfg["winlock"]

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled"))

    @property
    def applied(self) -> bool:
        return bool(self.cfg.get("applied"))

    @property
    def backup_file(self) -> Path:
        return LOCKSCREEN_DIR / "original_lockscreen.img"

    def set_enabled(self, on: bool) -> bool:
        if on == self.enabled:
            return True
        if on:
            LOCKSCREEN_DIR.mkdir(parents=True, exist_ok=True)
            # Back up the user's picture, unless our own picture is the one showing now.
            if not self.applied and not _run_winrt(lambda: _ls_backup(str(self.backup_file))):
                return False
            self.cfg["enabled"] = True
            self._key = ""
            self._mgr.media.acquire()
            self._mgr.save()
            self._on_media()
        else:
            self.cfg["enabled"] = False
            self._debounce.stop()
            self._idle.stop()
            self._mgr.media.release()
            self.restore()
            self._mgr.save()
        return True

    def _on_media(self):
        if not self.enabled:
            return
        m = self._mgr.media
        if m.playing:
            self._idle.stop()
            if m.track_key != self._key:
                self._key = m.track_key
                self._debounce.start(2500)          # skip past quick track flips
        elif self.applied and not self._idle.isActive():
            self._idle.start(self.RESTORE_AFTER_MS)

    def _apply(self):
        m = self._mgr.media
        if not self.enabled or not m.playing:
            return
        screen = QGuiApplication.primaryScreen()
        g = screen.geometry()
        dpr = screen.devicePixelRatio()
        img = self.render(int(g.width() * dpr), int(g.height() * dpr))
        # Windows caches the picture by file name, so alternate between two files.
        self._flip ^= 1
        path = LOCKSCREEN_DIR / f"now_playing_{self._flip}.png"
        LOCKSCREEN_DIR.mkdir(parents=True, exist_ok=True)
        img.save(str(path), "PNG")
        if _run_winrt(lambda: _ls_set_file(str(path))):
            self.cfg["applied"] = True
            self._mgr.save()

    def restore(self):
        if not self.applied:
            return
        if self.backup_file.exists() and _run_winrt(lambda: _ls_set_file(str(self.backup_file))):
            self.cfg["applied"] = False
            self._key = ""
            self._mgr._write()         # write now: this also runs while the app is quitting

    def render(self, W: int, H: int) -> QImage:
        """Blurred cover background with a big track card below where Windows draws its clock."""
        m = self._mgr.media
        accent = m.accent or self._mgr.accent
        img = QImage(W, H, QImage.Format.Format_RGB32)
        img.fill(QColor(10, 10, 14))
        p = QPainter(img)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        if m.art_image is not None:
            p.drawImage(0, 0, _blurred(m.art_image, W, H))
        g = QLinearGradient(0, 0, 0, H)
        g.setColorAt(0.0, QColor(0, 0, 0, 110))
        g.setColorAt(0.45, QColor(0, 0, 0, 80))
        g.setColorAt(1.0, QColor(0, 0, 0, 190))
        p.fillRect(img.rect(), g)

        art = H * 0.26
        info = m.info
        title = info.display_title() if info else ""
        artist = info.display_artist() if info else ""
        app = (info.app_name or "Media").upper() if info else ""
        tf = _font(H * 0.05, QFont.Weight.Bold, "Segoe UI")
        af = _font(H * 0.03, QFont.Weight.Normal, "Segoe UI")
        lf = _font(H * 0.019, QFont.Weight.Bold, "Segoe UI")
        text_w = min(W * 0.42, max(QFontMetrics(tf).horizontalAdvance(title),
                                   QFontMetrics(af).horizontalAdvance(artist), H * 0.3) * 1.08 + H * 0.02)
        gap = H * 0.04
        total = art + gap + text_w
        x0 = (W - total) / 2
        y0 = H * 0.5
        art_r = QRectF(x0, y0, art, art)

        glow = QRadialGradient(art_r.center(), art * 0.9)
        gc = QColor(accent)
        gc.setAlpha(120)
        glow.setColorAt(0.5, gc)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(art_r.center(), art * 0.9, art * 0.9)
        clip = QPainterPath()
        clip.addRoundedRect(art_r, art * 0.08, art * 0.08)
        p.save()
        p.setClipPath(clip)
        if m.art is not None:
            src = QRectF(m.art.rect())
            side = min(src.width(), src.height())
            p.drawPixmap(art_r, m.art, QRectF((src.width() - side) / 2, (src.height() - side) / 2, side, side))
        else:
            gg = QLinearGradient(art_r.topLeft(), art_r.bottomRight())
            gg.setColorAt(0, accent)
            gg.setColorAt(1, QColor(accent).darker(260))
            p.fillRect(art_r, gg)
            _draw_text(p, art_r, "♪", _font(art * 0.5, QFont.Weight.Bold, "Segoe UI Symbol"), QColor(255, 255, 255))
        p.restore()

        tx = art_r.right() + gap
        cy = art_r.center().y()
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        _draw_text(p, QRectF(tx, cy - H * 0.09, text_w, H * 0.03), f"NOW PLAYING · {app}", lf, accent, align)
        _draw_text(p, QRectF(tx, cy - H * 0.055, text_w, H * 0.065), title, tf, QColor(255, 255, 255), align, elide=True)
        _draw_text(p, QRectF(tx, cy + H * 0.012, text_w, H * 0.045), artist, af, QColor(255, 255, 255, 190),
                   align, elide=True)
        _draw_eq(p, QRectF(tx, cy + H * 0.075, H * 0.04, H * 0.03), accent, True)
        p.end()
        return img


# ── manager ──────────────────────────────────────────────────────────────────

class DesktopWidgetManager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = _load_config()
        self.media = MediaModel(self)
        self.weather = WeatherModel()
        self.news = NewsFeed(self)
        self.clock: Optional[ClockWidget] = None
        self.music: Optional[NowPlayingWidget] = None
        self.extras: Dict[str, QWidget] = {}            # more_widgets.py: weather, calendar, system…
        self.lock_clock = LockClock(self)
        self._raised = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._write)

        self._desk_timer = QTimer(self)                 # keeps widgets visible on Win+D
        self._desk_timer.timeout.connect(self._keep_on_desktop)
        self._idle_timer = QTimer(self)                 # opens the Lock Clock after idle
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start(15000)
        self._weather_timer = QTimer(self)              # weather line on the clock widget
        self._weather_timer.timeout.connect(lambda: self.clock is not None and self.clock.update())
        self._weather_timer.start(60000)

        self.media.changed.connect(self._sync_music_visibility)
        self._realize("clock")
        self._realize("music")
        try:
            import more_widgets
            self._extra_classes = more_widgets.WIDGET_CLASSES
            self._extra_titles = more_widgets.EXTRA_WIDGETS
            self._themes = more_widgets.THEMES
        except Exception as e:
            print(f"[desktop_widgets] more widgets unavailable: {e}")
            self._extra_classes, self._extra_titles, self._themes = {}, {}, {}
        for key in self._extra_classes:
            self._realize(key)
        self.lock_screen = LockScreenArt(self)

    @property
    def accent(self) -> QColor:
        c = QColor(self.cfg.get("accent", "#8b7bff"))
        return c if c.isValid() else QColor("#8b7bff")

    # persistence
    def save(self):
        self._save_timer.start(400)

    def _write(self):
        try:
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2)
        except OSError:
            pass

    # widgets
    def _realize(self, key: str):
        """Creates or removes one widget so it matches the settings: shown only when
        widgets are switched on *and* this widget is picked."""
        want = bool(self.cfg.get("show")) and bool(self.cfg[key].get("enabled"))
        if key in ("clock", "music"):
            w = getattr(self, key)
            if want:
                if w is None:
                    w = ClockWidget(self) if key == "clock" else NowPlayingWidget(self)
                    setattr(self, key, w)
                    w.place()
                    if key == "music":
                        self.media.acquire()          # keep polling even while auto-hidden
                w.show()
                if key == "music":
                    self._sync_music_visibility()
            elif w is not None:
                w.hide()
                w.deleteLater()
                setattr(self, key, None)
                if key == "music":
                    self.media.release()
        elif key in getattr(self, "_extra_classes", {}):
            w = self.extras.get(key)
            if want and w is None:
                w = self._extra_classes[key](self, key)
                self.extras[key] = w
                w.place()
                w.show()
            elif not want and w is not None:
                w.hide()
                w.deleteLater()
                del self.extras[key]
        any_on = bool(self.clock is not None or self.music is not None or getattr(self, "extras", None))
        if any_on and not self._desk_timer.isActive():
            self._desk_timer.start(1200)
        elif not any_on:
            self._desk_timer.stop()

    def set_show(self, on: bool, save: bool = True):
        """Master switch for every desktop widget (remembered)."""
        self.cfg["show"] = bool(on)
        for key in ("clock", "music", *getattr(self, "_extra_classes", {})):
            self._realize(key)
        if save:
            self.save()

    def set_enabled(self, key: str, on: bool, save: bool = True):
        self.cfg[key]["enabled"] = bool(on)
        if on and not self.cfg.get("show"):
            self.set_show(True, save=False)       # picking a widget means "show widgets"
        else:
            self._realize(key)
        if save:
            self.save()

    def all_widgets(self):
        return [w for w in (self.clock, self.music, *self.extras.values()) if w is not None]

    def set_extra(self, key: str, on: bool, save: bool = True):
        self.set_enabled(key, on, save)

    def set_theme(self, theme: str):
        self.cfg["theme"] = theme
        for w in self.extras.values():
            w.update()
        self.save()

    def _sync_music_visibility(self):
        if self.music is None:
            return
        want = self.media.has_media or not self.cfg["music"].get("auto_hide")
        if want and not self.music.isVisible():
            self.music.show()
        elif not want and self.music.isVisible():
            self.music.hide()

    def set_clock_style(self, style: str):
        self.cfg["clock"]["style"] = style
        if self.clock is not None:
            self.clock.apply_size()
        self.save()

    def cycle_clock_style(self):
        keys = list(CLOCK_STYLES)
        self.set_clock_style(keys[(keys.index(self.cfg["clock"]["style"]) + 1) % len(keys)])

    def cycle_lock_style(self):
        keys = list(CLOCK_STYLES)
        self.cfg["lock"]["style"] = keys[(keys.index(self.cfg["lock"]["style"]) + 1) % len(keys)]
        self.save()

    def set_clock_option(self, name: str, on: bool):
        self.cfg["clock"][name] = bool(on)
        if self.clock is not None:
            self.clock.apply_size()
        self.save()

    def set_size(self, size: str):
        self.cfg["size"] = size
        for w in self.all_widgets():
            w.apply_size()
        self.save()

    def set_auto_hide(self, on: bool):
        self.cfg["music"]["auto_hide"] = bool(on)
        self._sync_music_visibility()
        self.save()

    def set_24h(self, on: bool):
        self.cfg["use_24h"] = bool(on)
        for w in (self.clock, self.lock_clock):
            if w is not None:
                w.update()
        self.save()

    def set_news(self, on: bool):
        self.cfg["lock"]["news"] = bool(on)
        self.save()

    def set_winlock(self, on: bool):
        if not self.lock_screen.set_enabled(on):
            print("[desktop_widgets] could not read the current lock screen picture; option left off")

    def reset_positions(self):
        for key, w in (("clock", self.clock), ("music", self.music), *self.extras.items()):
            self.cfg[key]["pos"] = None
            if w is not None:
                w.move(w.default_pos())
        self.save()

    def show_lock_clock(self):
        self.lock_clock.open()

    # background behaviour
    def _keep_on_desktop(self):
        widgets = [w for w in self.all_widgets() if w.isVisible()]
        if not widgets or self.lock_clock.isVisible():
            return
        if _desktop_is_foreground():
            for w in widgets:
                if w.isMinimized():
                    w.showNormal()
                _set_z(w, top=True)
            self._raised = True
        elif self._raised:
            for w in widgets:
                _set_z(w, top=False)
            self._raised = False

    def _check_idle(self):
        mins = int(self.cfg["lock"].get("idle_minutes") or 0)
        if mins <= 0 or self.lock_clock.isVisible():
            return
        if _idle_seconds() >= mins * 60 and not _fullscreen_app_in_front():
            self.show_lock_clock()

    # menu shared by the tray and the widgets' right-click
    def populate_menu(self, menu: QMenu):
        def check(m, text, on, slot):
            a = QAction(text, m)
            a.setCheckable(True)
            a.setChecked(bool(on))
            a.toggled.connect(slot)
            m.addAction(a)

        def radio(title, options, current, setter):
            sub = menu.addMenu(title)
            grp = QActionGroup(sub)
            for key, label in options:
                a = QAction(label, sub)
                a.setCheckable(True)
                a.setChecked(key == current)
                a.triggered.connect(lambda _=False, k=key: setter(k))
                grp.addAction(a)
                sub.addAction(a)

        check(menu, "Show Desktop Widgets", self.cfg.get("show"), self.set_show)
        menu.addSeparator()
        shown = bool(self.cfg.get("show"))
        check(menu, "Clock Widget", shown and self.cfg["clock"].get("enabled"),
              lambda on: self.set_enabled("clock", on))
        check(menu, "Now Playing Widget", shown and self.cfg["music"].get("enabled"),
              lambda on: self.set_enabled("music", on))

        clock_menu = menu.addMenu("Clock Options")
        grp = QActionGroup(clock_menu)
        for key, label in CLOCK_STYLES.items():
            a = QAction(label, clock_menu)
            a.setCheckable(True)
            a.setChecked(key == self.cfg["clock"]["style"])
            a.triggered.connect(lambda _=False, k=key: self.set_clock_style(k))
            grp.addAction(a)
            clock_menu.addAction(a)
        clock_menu.addSeparator()
        check(clock_menu, "Show Weather", self.cfg["clock"].get("weather"),
              lambda on: self.set_clock_option("weather", on))
        check(clock_menu, "Glass Background", self.cfg["clock"].get("glass"),
              lambda on: self.set_clock_option("glass", on))
        check(clock_menu, "24-hour Time", self.cfg["use_24h"], self.set_24h)

        if self._extra_classes:
            more = menu.addMenu("More Widgets")
            for key, (title, _default) in self._extra_titles.items():
                check(more, title, shown and self.cfg[key].get("enabled"),
                      lambda on, k=key: self.set_extra(k, on))
            radio("Widget Theme", list(self._themes.items()), self.cfg.get("theme", "macos"), self.set_theme)
        radio("Widget Size", [(k, v[0]) for k, v in SIZES.items()], self.cfg["size"], self.set_size)
        check(menu, "Hide Music Widget When Nothing Plays", self.cfg["music"].get("auto_hide"), self.set_auto_hide)
        menu.addSeparator()

        show = QAction("Show Lock Clock Now", menu)
        show.triggered.connect(self.show_lock_clock)
        menu.addAction(show)

        def set_lock_style(k):
            self.cfg["lock"]["style"] = k
            self.save()

        radio("Lock Clock Style", list(CLOCK_STYLES.items()), self.cfg["lock"]["style"], set_lock_style)

        def set_idle(m):
            self.cfg["lock"]["idle_minutes"] = m
            self.save()

        radio("Show Lock Clock When Idle",
              [(m, "Never" if m == 0 else f"After {m} minutes") for m in IDLE_CHOICES],
              int(self.cfg["lock"].get("idle_minutes") or 0), set_idle)
        check(menu, "Headlines on Lock Clock", self.cfg["lock"].get("news", True), self.set_news)
        check(menu, "Show Music on Windows Lock Screen", self.lock_screen.enabled, self.set_winlock)
        menu.addSeparator()
        reset = QAction("Reset Widget Positions", menu)
        reset.triggered.connect(self.reset_positions)
        menu.addAction(reset)


_manager: Optional[DesktopWidgetManager] = None


def install() -> Optional[DesktopWidgetManager]:
    """Creates the widgets once per process (call after the QApplication exists)."""
    global _manager
    if _manager is None and QApplication.instance() is not None:
        try:
            _manager = DesktopWidgetManager(QApplication.instance())
        except Exception as e:
            print(f"[desktop_widgets] could not start: {e}")
            _manager = None
    return _manager


def manager() -> Optional[DesktopWidgetManager]:
    return _manager


if __name__ == "__main__":       # preview: python desktop_widgets.py [lock]
    import sys
    app = QApplication(sys.argv)
    mgr = install()
    if mgr and len(sys.argv) > 1 and sys.argv[1] == "lock":
        QTimer.singleShot(300, mgr.show_lock_clock)
    sys.exit(app.exec())
