"""
Desktop widgets for PixelPet.

  • ClockWidget       – a clock that sits on the wallpaper (4 styles)
  • NowPlayingWidget  – album art, title, progress and prev / play / next
  • LockClock         – a full-screen standby "lock screen" face with the clock
                        and the music card. Opens from the tray, or by itself
                        after the PC has been idle for a while.

Windows does not let apps draw on its real lock screen, so the Lock Clock is
our own full-screen layer: it never locks the PC and goes away on a click or
key press.

Widgets stay under normal windows (bottom-most) and come back on top of the
desktop when you press Win+D. State lives in %APPDATA%/PixelPet/desktop_widgets.json.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import (QEasingCurve, QObject, QPoint, QPointF, QPropertyAnimation,
                            QRectF, Qt, QTimer, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont, QFontMetrics, QGuiApplication,
                           QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

CONFIG_FILE = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "desktop_widgets.json"

CLOCK_STYLES: Dict[str, str] = {
    "bold": "Bold Stacked",
    "digital": "Digital",
    "analog": "Analog",
    "minimal": "Minimal",
}
IDLE_CHOICES = (0, 2, 5, 10, 15, 30)

DEFAULT_CONFIG = {
    "use_24h": False,
    "accent": "#8b7bff",
    "clock": {"enabled": True, "style": "bold", "pos": None},
    "music": {"enabled": True, "pos": None},
    "lock": {"style": "digital", "idle_minutes": 0},
}

FONT_FAMILY = "Segoe UI Variable Display"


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
    mon = _user32.MonitorFromWindow(hwnd, 2)

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                    ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not _user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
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
        p.setPen(QPen(QColor(255, 255, 255, 45), max(1.0, side * 0.006)))
        p.setBrush(QColor(12, 12, 18, 150))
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


# ── shared music state ───────────────────────────────────────────────────────

class MediaModel(QObject):
    """Polls MediaService only while a music widget or the Lock Clock is showing."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._svc = None
        self.info = None
        self.art: Optional[QPixmap] = None
        self.accent: Optional[QColor] = None
        self._art_key = ""
        self._users = 0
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
    def has_media(self) -> bool:
        return bool(self.info is not None and self.info.has_media)

    @property
    def playing(self) -> bool:
        return bool(self.has_media and self.info.is_playing)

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
            self.art, self.accent = None, None
            if key:
                img = QImage.fromData(info.thumbnail_bytes)
                if not img.isNull():
                    self.art = QPixmap.fromImage(img.scaled(
                        320, 320, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation))
                    avg = img.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
                    h, s, l, _ = avg.getHslF()
                    self.accent = QColor.fromHslF(max(0.0, h), max(0.45, s), min(0.66, max(0.52, l)))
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


def paint_media_card(p: QPainter, r: QRectF, model: MediaModel, accent: QColor,
                     hover: str = "", large: bool = False, glass: bool = True) -> Dict[str, QRectF]:
    """Draws the now-playing card; returns hit rects for prev / play / next."""
    h = r.height()
    rad = h * 0.16
    a = model.accent or accent
    if glass:
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.setBrush(QColor(255, 255, 255, 24) if large else QColor(16, 16, 22, 220))
        p.drawRoundedRect(r, rad, rad)
        g = QLinearGradient(r.topLeft(), r.topRight())
        tint = QColor(a)
        tint.setAlpha(70)
        g.setColorAt(0.0, tint)
        g.setColorAt(0.7, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, rad, rad)

    pad = h * 0.13
    art_r = QRectF(r.left() + pad, r.top() + pad, h - 2 * pad, h - 2 * pad)
    clip = QPainterPath()
    clip.addRoundedRect(art_r, h * 0.1, h * 0.1)
    p.save()
    p.setClipPath(clip)
    if model.art is not None:
        src = QRectF(model.art.rect())
        side = min(src.width(), src.height())
        p.drawPixmap(art_r, model.art, QRectF((src.width() - side) / 2, (src.height() - side) / 2, side, side))
    else:
        g = QLinearGradient(art_r.topLeft(), art_r.bottomRight())
        g.setColorAt(0, a)
        g.setColorAt(1, QColor(a).darker(260))
        p.fillRect(art_r, g)
        _draw_text(p, art_r, "♪", _font(art_r.height() * 0.5, QFont.Weight.Bold, "Segoe UI Symbol"),
                   QColor(255, 255, 255, 220), shadow=False)
    p.restore()

    tx = art_r.right() + pad * 0.95
    tw = r.right() - pad - tx
    info = model.info if model.has_media else None
    app = (info.app_name or "Media") if info else "Music"
    title = info.display_title() if info else "Not playing"
    artist = info.display_artist() if info else "Play something to see it here"

    _draw_text(p, QRectF(tx, r.top() + h * 0.12, tw, h * 0.12), app.upper(),
               _font(h * 0.075, QFont.Weight.Bold, "Segoe UI"), a,
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
    _draw_text(p, QRectF(tx, r.top() + h * 0.24, tw, h * 0.18), title,
               _font(h * 0.13, QFont.Weight.Bold, "Segoe UI"), QColor(255, 255, 255, 245),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)
    _draw_text(p, QRectF(tx, r.top() + h * 0.41, tw, h * 0.14), artist,
               _font(h * 0.1, QFont.Weight.Normal, "Segoe UI"), QColor(255, 255, 255, 170),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=True)

    pos, dur = model.progress()
    bar_y = r.top() + h * 0.6
    bar = QRectF(tx, bar_y, tw, max(2.0, h * 0.025))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 40))
    p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
    if dur > 0:
        done = QRectF(bar.left(), bar.top(), bar.width() * min(1.0, pos / dur), bar.height())
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawRoundedRect(done, bar.height() / 2, bar.height() / 2)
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
    return rects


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

    # placement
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

    # dragging (anything moved less than a few px counts as a click)
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.globalPosition().toPoint()
            self._press_pos = self.pos()
            self._dragged = False

    def mouseMoveEvent(self, e):
        if self._press is not None and not self._mgr.cfg.get("locked"):
            delta = e.globalPosition().toPoint() - self._press
            if self._dragged or delta.manhattanLength() > 5:
                self._dragged = True
                self.move(self._press_pos + delta)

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
    SIZES = {"bold": (240, 270), "digital": (380, 160), "analog": (240, 275), "minimal": (380, 170)}

    def __init__(self, manager):
        super().__init__(manager)
        self._last_paint_key = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.apply_style()

    @property
    def style(self) -> str:
        return self._mgr.cfg["clock"]["style"]

    def apply_style(self):
        self.setFixedSize(*self.SIZES.get(self.style, self.SIZES["bold"]))
        self.update()

    def default_pos(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(g.right() - self.width() - 40, g.top() + 70)

    def _tick(self):
        now = datetime.now()
        needs_seconds = self.style in ("digital", "analog")
        key = (now.second if needs_seconds else now.minute, now.minute, self.style)
        if key != self._last_paint_key:
            self.update()

    def showEvent(self, e):
        self._timer.start(1000)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def clicked(self, pos):
        self._mgr.cycle_clock_style()

    def paintEvent(self, e):
        now = datetime.now()
        self._last_paint_key = (now.second if self.style in ("digital", "analog") else now.minute,
                                now.minute, self.style)
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.paint_hit_area(p)
        paint_clock(p, QRectF(self.rect()).adjusted(8, 8, -8, -8), self.style, now,
                    self._mgr.accent, self._mgr.cfg["use_24h"])
        p.end()


class NowPlayingWidget(_DesktopWidget):
    KEY = "music"

    def __init__(self, manager):
        super().__init__(manager)
        self.setFixedSize(380, 128)
        self._hover = ""
        self._btns: Dict[str, QRectF] = {}
        manager.media.changed.connect(self.update)

    def default_pos(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        clock = self._mgr.clock
        y = (clock.y() + clock.height() + 16) if clock is not None and clock.isVisible() else g.top() + 360
        return QPoint(g.right() - self.width() - 40, y)

    def showEvent(self, e):
        self._mgr.media.acquire()
        super().showEvent(e)

    def hideEvent(self, e):
        self._mgr.media.release()
        super().hideEvent(e)

    def _hit(self, pos: QPointF) -> str:
        for name, r in self._btns.items():
            if r.adjusted(-6, -6, 6, 6).contains(pos):
                return name
        return ""

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        hv = "" if self._dragged else self._hit(e.position())
        if hv != self._hover:
            self._hover = hv
            self.setCursor(Qt.CursorShape.PointingHandCursor if hv else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        if self._hover:
            self._hover = ""
            self.update()

    def clicked(self, pos):
        btn = self._hit(pos)
        if btn:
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
    def __init__(self, manager: "DesktopWidgetManager"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self._mgr = manager
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._bg: Optional[QPixmap] = None
        self._bg_key = None
        self._btns: Dict[str, QRectF] = {}
        self._clock_rect = QRectF()
        self._hover = ""
        self._closing = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(260)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self._fade_done)
        manager.media.changed.connect(self.update)

    def open(self):
        if self.isVisible() and not self._closing:
            return
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._bg_key = None
        self._closing = False
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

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
            self._bg = None        # free the full-screen background while hidden

    def showEvent(self, e):
        self._mgr.media.acquire()
        self._timer.start(1000)
        super().showEvent(e)

    def hideEvent(self, e):
        self._mgr.media.release()
        self._timer.stop()
        super().hideEvent(e)

    # input: buttons act, the clock cycles styles, anything else dismisses
    def _hit(self, pos: QPointF) -> str:
        for name, r in self._btns.items():
            if r.adjusted(-10, -10, 10, 10).contains(pos):
                return name
        return ""

    def mouseMoveEvent(self, e):
        hv = self._hit(e.position())
        if hv != self._hover:
            self._hover = hv
            self.update()

    def mouseReleaseEvent(self, e):
        btn = self._hit(e.position())
        if btn:
            self._mgr.media.command(btn)
        elif self._clock_rect.contains(e.position()):
            self._mgr.cycle_lock_style()
            self.update()
        else:
            self.dismiss()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_MediaPlay or e.key() == Qt.Key.Key_MediaTogglePlayPause:
            self._mgr.media.command("play")
            return
        self.dismiss()

    def wheelEvent(self, e):
        self.dismiss()

    # drawing
    def _background(self) -> QPixmap:
        """Blurred album art while music plays, else the blurred wallpaper."""
        m = self._mgr.media
        key = (self.size().width(), self.size().height(), m._art_key if m.art is not None else "")
        if self._bg is not None and key == self._bg_key:
            return self._bg
        src = None
        if m.art is not None:
            src = m.art.toImage()
        else:
            path = _wallpaper_path()
            if path and os.path.exists(path):
                img = QImage(path)
                if not img.isNull():
                    src = img
        out = QPixmap(self.size())
        out.fill(QColor(8, 8, 12))
        if src is not None:
            # Scaling down hard then back up is a cheap, good-looking blur.
            small = src.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            small = small.scaled(12, 12, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation)
            big = small.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            p = QPainter(out)
            p.drawImage(QPointF((out.width() - big.width()) / 2, (out.height() - big.height()) / 2), big)
            p.end()
        p = QPainter(out)
        g = QLinearGradient(0, 0, 0, out.height())
        g.setColorAt(0.0, QColor(0, 0, 0, 120))
        g.setColorAt(0.5, QColor(0, 0, 0, 90))
        g.setColorAt(1.0, QColor(0, 0, 0, 190))
        p.fillRect(out.rect(), g)
        p.end()
        self._bg, self._bg_key = out, key
        return out

    def paintEvent(self, e):
        W, H = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(0, 0, self._background())
        accent = self._mgr.media.accent or self._mgr.accent
        style = self._mgr.cfg["lock"]["style"]

        # status line
        bat = _battery()
        if bat:
            pct, charging = bat
            _draw_text(p, QRectF(W - 220, 24, 190, 30), f"{pct}%{'  ⚡' if charging else ''}",
                       _font(17, QFont.Weight.DemiBold, "Segoe UI"), QColor(255, 255, 255, 210),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # clock
        cw = min(W * 0.62, 760 if style in ("digital", "minimal") else 440)
        ch = H * (0.42 if style in ("bold", "analog") else 0.3)
        self._clock_rect = QRectF((W - cw) / 2, H * 0.1, cw, ch)
        paint_clock(p, self._clock_rect, style, datetime.now(), accent, self._mgr.cfg["use_24h"])

        # music card
        card_h = max(140.0, min(170.0, H * 0.16))
        card_w = min(W * 0.8, card_h * 3.9)
        card = QRectF((W - card_w) / 2, self._clock_rect.bottom() + H * 0.07, card_w, card_h)
        self._btns = paint_media_card(p, card, self._mgr.media, accent, self._hover, large=True)

        _draw_text(p, QRectF(0, H - 70, W, 30), "Click anywhere or press a key to close  ·  Tap the clock to change its style",
                   _font(13, QFont.Weight.Normal, "Segoe UI"), QColor(255, 255, 255, 120))
        p.end()


# ── manager ──────────────────────────────────────────────────────────────────

class DesktopWidgetManager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = _load_config()
        self.media = MediaModel(self)
        self.clock: Optional[ClockWidget] = None
        self.music: Optional[NowPlayingWidget] = None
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

        self.set_enabled("clock", self.cfg["clock"]["enabled"], save=False)
        self.set_enabled("music", self.cfg["music"]["enabled"], save=False)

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
    def set_enabled(self, key: str, on: bool, save: bool = True):
        self.cfg[key]["enabled"] = bool(on)
        attr = "clock" if key == "clock" else "music"
        w = getattr(self, attr)
        if on:
            if w is None:
                w = ClockWidget(self) if key == "clock" else NowPlayingWidget(self)
                setattr(self, attr, w)
                w.place()
            w.show()
        elif w is not None:
            w.hide()
            w.deleteLater()
            setattr(self, attr, None)
        any_on = self.clock is not None or self.music is not None
        if any_on and not self._desk_timer.isActive():
            self._desk_timer.start(1200)
        elif not any_on:
            self._desk_timer.stop()
        if save:
            self.save()

    def set_clock_style(self, style: str):
        self.cfg["clock"]["style"] = style
        if self.clock is not None:
            self.clock.apply_style()
        self.save()

    def cycle_clock_style(self):
        keys = list(CLOCK_STYLES)
        self.set_clock_style(keys[(keys.index(self.cfg["clock"]["style"]) + 1) % len(keys)])

    def cycle_lock_style(self):
        keys = list(CLOCK_STYLES)
        self.cfg["lock"]["style"] = keys[(keys.index(self.cfg["lock"]["style"]) + 1) % len(keys)]
        self.save()

    def set_24h(self, on: bool):
        self.cfg["use_24h"] = bool(on)
        for w in (self.clock, self.lock_clock):
            if w is not None:
                w.update()
        self.save()

    def reset_positions(self):
        for key, w in (("clock", self.clock), ("music", self.music)):
            self.cfg[key]["pos"] = None
            if w is not None:
                w.move(w.default_pos())
        self.save()

    def show_lock_clock(self):
        self.lock_clock.open()

    # background behaviour
    def _keep_on_desktop(self):
        widgets = [w for w in (self.clock, self.music) if w is not None]
        if not widgets or self.lock_clock.isVisible():
            return
        if _desktop_is_foreground():
            for w in widgets:
                if not w.isVisible() or w.isMinimized():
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
        def check(text, on, slot):
            a = QAction(text, menu)
            a.setCheckable(True)
            a.setChecked(bool(on))
            a.toggled.connect(slot)
            menu.addAction(a)

        check("Clock Widget", self.clock is not None, lambda on: self.set_enabled("clock", on))
        check("Now Playing Widget", self.music is not None, lambda on: self.set_enabled("music", on))

        def style_menu(title, current, setter):
            sub = menu.addMenu(title)
            grp = QActionGroup(sub)
            for key, label in CLOCK_STYLES.items():
                a = QAction(label, sub)
                a.setCheckable(True)
                a.setChecked(key == current)
                a.triggered.connect(lambda _=False, k=key: setter(k))
                grp.addAction(a)
                sub.addAction(a)

        style_menu("Clock Style", self.cfg["clock"]["style"], self.set_clock_style)
        check("24-hour Time", self.cfg["use_24h"], self.set_24h)
        menu.addSeparator()

        show = QAction("Show Lock Clock Now", menu)
        show.triggered.connect(self.show_lock_clock)
        menu.addAction(show)

        def set_lock_style(k):
            self.cfg["lock"]["style"] = k
            self.save()

        style_menu("Lock Clock Style", self.cfg["lock"]["style"], set_lock_style)
        idle = menu.addMenu("Show Lock Clock When Idle")
        grp = QActionGroup(idle)
        current = int(self.cfg["lock"].get("idle_minutes") or 0)
        for mins in IDLE_CHOICES:
            a = QAction("Never" if mins == 0 else f"After {mins} minutes", idle)
            a.setCheckable(True)
            a.setChecked(mins == current)

            def pick(_=False, m=mins):
                self.cfg["lock"]["idle_minutes"] = m
                self.save()
            a.triggered.connect(pick)
            grp.addAction(a)
            idle.addAction(a)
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
