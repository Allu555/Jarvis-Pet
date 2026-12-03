"""
Ambient polish effects for Origin Island (mixed into ``OriginIsland``):

  • Unveil sheen  – a soft diagonal light sweep across a card as it opens
  • Cursor spotlight – a faint glow that follows the mouse over expanded cards
  • Border shimmer – a short highlight that travels along the outline on open

All effects are clipped to the island's body path, time-based (frame-rate
independent) and fully idle (no repaints) once they've finished.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QCursor, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)

SHEEN_DURATION = 0.95        # seconds for the unveil sweep
SPOT_RADIUS = 170.0
SPOT_ALPHA = 20              # peak alpha of the cursor spotlight (over content)
SPOT_FOLLOW = 14.0           # higher = snappier follow


class IslandFxMixin:

    def _init_fx(self):
        self._fx_sheen_t0 = -10.0
        self._fx_spot_x = 0.0
        self._fx_spot_y = 0.0
        self._fx_spot_alpha = 0.0
        self._fx_last = time.monotonic()

    # ── triggers ─────────────────────────────────────────────────────────────

    def _fx_on_expand(self):
        self._fx_sheen_t0 = time.monotonic()

    # ── state ────────────────────────────────────────────────────────────────

    def _fx_sheen_progress(self) -> float:
        return (time.monotonic() - self._fx_sheen_t0) / SHEEN_DURATION

    def _fx_active(self) -> bool:
        """True while an effect still needs frames."""
        reveal_target = 1.0 if self._is_hovered else 0.0
        return ((self._fx_sheen_progress() < 1.0) or self._fx_spot_alpha > 0.01
                or abs(getattr(self, "_close_reveal", 0.0) - reveal_target) > 0.01)

    # ── painting ─────────────────────────────────────────────────────────────

    def _paint_fx(self, p: QPainter, path: QPainterPath, w: int, h: int):
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._fx_last))
        self._fx_last = now

        expanded = self._state != self.STATE_COMPACT and h > 60 and not getattr(self, "_is_retracted", False)

        # Header ✕ reveal (painted by the tab header; eased here once per frame)
        reveal_target = 1.0 if (expanded and self._is_hovered) else 0.0
        self._close_reveal += (reveal_target - self._close_reveal) * min(1.0, dt * 10.0)
        if abs(self._close_reveal - reveal_target) < 0.01:
            self._close_reveal = reveal_target
        accent = getattr(self, "_dynamic_accent_color", QColor(255, 255, 255))
        if not self._is_genuine_music_playing():
            accent = QColor(170, 200, 255)

        p.save()
        p.setClipPath(path)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. Cursor spotlight
        target_alpha = 1.0 if (expanded and self._is_hovered) else 0.0
        self._fx_spot_alpha += (target_alpha - self._fx_spot_alpha) * min(1.0, dt * 8.0)
        local = self.mapFromGlobal(QCursor.pos())
        k = min(1.0, dt * SPOT_FOLLOW)
        if self._fx_spot_alpha < 0.02:
            self._fx_spot_x, self._fx_spot_y = float(local.x()), float(local.y())
        else:
            self._fx_spot_x += (local.x() - self._fx_spot_x) * k
            self._fx_spot_y += (local.y() - self._fx_spot_y) * k
        if self._fx_spot_alpha > 0.01:
            a = int(SPOT_ALPHA * self._fx_spot_alpha)
            g = QRadialGradient(QPointF(self._fx_spot_x, self._fx_spot_y), SPOT_RADIUS)
            g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), a))
            g.setColorAt(0.45, QColor(accent.red(), accent.green(), accent.blue(), int(a * 0.35)))
            g.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            p.fillRect(QRectF(0, 0, w, h), QBrush(g))

        # 2. Unveil sheen (diagonal light band sweeping left → right)
        prog = self._fx_sheen_progress()
        if 0.0 <= prog < 1.0 and expanded:
            e = 1.0 - (1.0 - prog) ** 3                 # ease-out cubic
            band = max(70.0, w * 0.2)
            x = -band + e * (w + band * 2.0)
            fade = math.sin(math.pi * prog)              # in and out
            g = QLinearGradient(x - band, 0, x + band, h * 0.6)
            g.setColorAt(0.0, QColor(255, 255, 255, 0))
            g.setColorAt(0.5, QColor(255, 255, 255, int(40 * fade)))
            g.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(0, 0, w, h), QBrush(g))

            # 3. Border shimmer riding the outline with the sheen
            pen_g = QLinearGradient(x - band * 0.6, 0, x + band * 0.6, 0)
            pen_g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            pen_g.setColorAt(0.5, QColor(accent.red(), accent.green(), accent.blue(), int(150 * fade)))
            pen_g.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            p.setPen(QPen(QBrush(pen_g), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        p.restore()
