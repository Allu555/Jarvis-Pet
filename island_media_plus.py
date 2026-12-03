"""
Phase 2 Media+ Enhancements for Origin Island (M2):
  • #9  Music visualizer (3 styles: bars, waveform, pulse_dots; 30 fps cap)
  • #10 Album-art glow 400 ms crossfade (dominant + vibrant colors)
  • #12 Karaoke mode (centered frameless overlay: current + next lyric line)
  • #19 Caps/Num lock & brightness/volume HUD helpers
  • #22 Swipe/scroll gestures (Shift+scroll = brightness, horizontal swipe = track skip)
"""

from __future__ import annotations

import ctypes
import math
import os
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


# ── #10 Album-art color crossfade (400 ms) ───────────────────────────────────

def lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    u = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * u)),
        int(round(c1.green() + (c2.green() - c1.green()) * u)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * u)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * u)),
    )


class AlbumGlowCrossfade:
    """Smooth 400 ms crossfade between previous and current (dominant, vibrant) colors."""

    DURATION_SEC = 0.40

    def __init__(self) -> None:
        self._from_dom = QColor(40, 40, 50)
        self._from_vib = QColor(120, 120, 160)
        self._to_dom = QColor(40, 40, 50)
        self._to_vib = QColor(120, 120, 160)
        self._start_ts = 0.0

    def set_target(self, dominant: QColor, vibrant: QColor, now: Optional[float] = None) -> None:
        t = time.monotonic() if now is None else now
        cur_dom, cur_vib = self.current(t)
        if dominant == self._to_dom and vibrant == self._to_vib:
            return
        self._from_dom, self._from_vib = cur_dom, cur_vib
        self._to_dom, self._to_vib = QColor(dominant), QColor(vibrant)
        self._start_ts = t

    def current(self, now: Optional[float] = None) -> Tuple[QColor, QColor]:
        t = time.monotonic() if now is None else now
        if self._start_ts <= 0.0:
            return self._to_dom, self._to_vib
        prog = min(1.0, max(0.0, (t - self._start_ts) / self.DURATION_SEC))
        return lerp_color(self._from_dom, self._to_dom, prog), lerp_color(self._from_vib, self._to_vib, prog)


# ── #9 Music Visualizer (30 fps cap, 3 styles) ───────────────────────────────

class VisualizerEngine:
    """Renders 'bars', 'waveform', or 'pulse_dots' capped at 30 fps."""

    STYLES = ("bars", "waveform", "pulse_dots")

    def __init__(self, bar_count: int = 16) -> None:
        self.style = "bars"
        self.bars: List[float] = [0.1] * bar_count
        self._last_step = 0.0

    def set_style(self, style: str) -> None:
        if style in self.STYLES:
            self.style = style

    def update_peaks(self, peaks: List[float], beat_pulse: float = 0.0, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        if t - self._last_step < (1.0 / 30.0):
            return False
        self._last_step = t
        n = len(self.bars)
        for i in range(n):
            raw = peaks[i % len(peaks)] if peaks else 0.08
            target = min(1.0, max(0.06, float(raw) + beat_pulse * 0.25))
            self.bars[i] = self.bars[i] * 0.55 + target * 0.45
        return True

    def paint(self, painter: QPainter, rect: QRectF, accent: QColor) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        n = len(self.bars)
        if self.style == "waveform":
            path = QPainterPath()
            mid_y = rect.center().y()
            step_x = rect.width() / max(1, n - 1)
            for i, v in enumerate(self.bars):
                px = rect.left() + i * step_x
                amp = v * (rect.height() * 0.45)
                py = mid_y + (amp if i % 2 == 0 else -amp)
                if i == 0:
                    path.moveTo(px, py)
                else:
                    path.lineTo(px, py)
            painter.setPen(QPen(accent, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        elif self.style == "pulse_dots":
            step_x = rect.width() / max(1, n)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            for i, v in enumerate(self.bars):
                r = 1.5 + v * 3.5
                cx = rect.left() + (i + 0.5) * step_x
                painter.drawEllipse(QPointF(cx, rect.center().y()), r, r)
        else:
            gap = 2.0
            bw = max(2.0, (rect.width() - gap * (n - 1)) / max(1, n))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            for i, v in enumerate(self.bars):
                bh = max(3.0, v * rect.height())
                bx = rect.left() + i * (bw + gap)
                by = rect.bottom() - bh
                painter.drawRoundedRect(QRectF(bx, by, bw, bh), 1.5, 1.5)
        painter.restore()


# ── #19 CapsLock / NumLock Helper ────────────────────────────────────────────

def get_lock_key_states() -> Tuple[bool, bool]:
    """Return (caps_lock_on, num_lock_on) on Windows."""
    if os.name != "nt":
        return False, False
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        caps = bool(u32.GetKeyState(0x14) & 1)
        num = bool(u32.GetKeyState(0x90) & 1)
        return caps, num
    except Exception:
        return False, False


# ── #12 Karaoke Mode Overlay ─────────────────────────────────────────────────

class KaraokeOverlay(QWidget):
    """Centered frameless lyric overlay highlighting current line + dimmed next line."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.current_line = ""
        self.next_line = ""
        self.accent = QColor(130, 190, 255)
        self.resize(680, 110)

    def set_lines(self, current: str, nxt: str = "", accent: Optional[QColor] = None) -> None:
        self.current_line = current or ""
        self.next_line = nxt or ""
        if accent is not None:
            self.accent = QColor(accent)
        self.update()

    def show_centered(self) -> None:
        sc = QGuiApplication.primaryScreen()
        if sc:
            g = sc.availableGeometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.bottom() - self.height() - 48)
        self.show()

    def mouseDoubleClickEvent(self, event) -> None:
        self.hide()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        p.setBrush(QColor(12, 12, 16, 210))
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 18.0, 18.0)

        p.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        p.setPen(self.accent if self.current_line else QColor(220, 220, 225))
        p.drawText(QRectF(20, 16, self.width() - 40, 42), Qt.AlignmentFlag.AlignCenter, self.current_line or "♪ Instrumental ♪")

        p.setFont(QFont("Segoe UI", 11))
        p.setPen(QColor(200, 200, 210, 145))
        p.drawText(QRectF(20, 62, self.width() - 40, 32), Qt.AlignmentFlag.AlignCenter, self.next_line)


# ── OriginIsland Mixin ───────────────────────────────────────────────────────

class MediaPlusMixin:
    """Mixed into OriginIsland for M2 features (#9, #10, #12, #19, #22)."""

    def _init_media_plus(self) -> None:
        self._glow_crossfade = AlbumGlowCrossfade()
        self._visualizer = VisualizerEngine()
        self._karaoke_overlay: Optional[KaraokeOverlay] = None
        self._karaoke_enabled = False
        self._last_swipe_ts = 0.0

    def toggle_karaoke_mode(self, enable: Optional[bool] = None) -> bool:
        if enable is None:
            enable = not getattr(self, "_karaoke_enabled", False)
        self._karaoke_enabled = bool(enable)
        if self._karaoke_enabled:
            if self._karaoke_overlay is None:
                self._karaoke_overlay = KaraokeOverlay()
            self._sync_karaoke_overlay()
            self._karaoke_overlay.show_centered()
        elif self._karaoke_overlay is not None:
            self._karaoke_overlay.hide()
        return self._karaoke_enabled

    def _sync_karaoke_overlay(self) -> None:
        if not getattr(self, "_karaoke_enabled", False) or self._karaoke_overlay is None:
            return
        lines = getattr(self, "_lyrics_lines", []) or []
        idx = getattr(self, "_lyrics_active_idx", 0)
        cur = lines[idx][1] if 0 <= idx < len(lines) else ""
        nxt = lines[idx + 1][1] if 0 <= idx + 1 < len(lines) else ""
        accent = getattr(self, "_dynamic_accent_color", QColor(130, 190, 255))
        self._karaoke_overlay.set_lines(cur, nxt, accent)

    def _handle_swipe_or_brightness_wheel(self, delta_y: int, delta_x: int, modifiers) -> bool:
        """#22: Shift+scroll = brightness; horizontal swipe = next/prev track."""
        if modifiers & Qt.KeyboardModifier.ShiftModifier and delta_y != 0 and hasattr(self, "_set_brightness"):
            cur = float(getattr(self, "_control_brightness", 50.0))
            step = 5.0 if delta_y > 0 else -5.0
            nxt = max(0.0, min(100.0, cur + step))
            self._set_brightness(nxt)
            if hasattr(self, "show_system_hud"):
                self.show_system_hud("brightness", text=f"☀ {int(round(nxt))}%", duration=1.5)
            return True

        now = time.monotonic()
        if abs(delta_x) >= 120 and (now - getattr(self, "_last_swipe_ts", 0.0)) > 0.45:
            self._last_swipe_ts = now
            media = getattr(self, "_media", None)
            if media is not None:
                if delta_x < 0 and hasattr(media, "next_track"):
                    media.next_track()
                    return True
                if delta_x > 0 and hasattr(media, "prev_track"):
                    media.prev_track()
                    return True
        return False
