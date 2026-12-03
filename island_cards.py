"""
Notification & screenshot card for Origin Island.

A cleaner card than the original toast: app badge or screenshot thumbnail on
the left, app / time / title / two-line body in the middle, round vector
action buttons on the right, and a thin countdown bar until auto-dismiss.
Screenshots (Screenshots folder or a copied image) get a real thumbnail and
Copy / Open / Folder actions.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication

NOTIF_DISMISS_MS = 6000
CLIP_DIR = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "clips"

_BRANDS = (
    ("whatsapp", QColor(37, 211, 102), "W"),
    ("discord", QColor(88, 101, 242), "D"),
    ("telegram", QColor(36, 161, 222), "T"),
    ("calendar", QColor(234, 67, 53), "C"),
    ("spotify", QColor(30, 215, 96), "S"),
    ("outlook", QColor(0, 120, 212), "O"),
    ("mail", QColor(0, 120, 212), "M"),
    ("gmail", QColor(234, 67, 53), "G"),
    ("teams", QColor(98, 100, 167), "T"),
    ("slack", QColor(224, 30, 90), "S"),
    ("screenshot", QColor(10, 132, 255), ""),
    ("timer", QColor(255, 159, 10), ""),
    ("network", QColor(52, 199, 89), ""),
    ("live score", QColor(255, 214, 10), ""),
    ("ticker", QColor(191, 90, 242), ""),
)


def brand_for(app_name: str) -> Tuple[QColor, str]:
    low = (app_name or "").lower()
    for key, col, glyph in _BRANDS:
        if key in low:
            return QColor(col), glyph
    first = next((c for c in app_name if c.isalnum()), "")
    return QColor(10, 132, 255), first.upper()


def relative_time(ts: float, now: Optional[float] = None) -> str:
    d = max(0, int((time.time() if now is None else now) - ts))
    if d < 10:
        return "now"
    if d < 60:
        return f"{d}s ago"
    if d < 3600:
        return f"{d // 60}m ago"
    return f"{d // 3600}h ago"


def wrap_two_lines(fm: QFontMetrics, text: str, width: int) -> List[str]:
    """Greedy word wrap into at most two lines, eliding the second."""
    words = (text or "").replace("\n", " ").split()
    if not words:
        return []
    line1 = ""
    i = 0
    while i < len(words):
        trial = (line1 + " " + words[i]).strip()
        if fm.horizontalAdvance(trial) > width:
            break
        line1 = trial
        i += 1
    if not line1:  # single very long word
        return [fm.elidedText(text, Qt.TextElideMode.ElideRight, width)]
    rest = " ".join(words[i:])
    if not rest:
        return [line1]
    return [line1, fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)]


class NotifCardMixin:
    """Mixed into OriginIsland: paints and handles the notification card."""

    # ── data ──────────────────────────────────────────────────────────────

    def _notif(self) -> dict:
        return getattr(self, "_current_notification", None) or {
            "app_name": "Notification", "title": "", "body": "", "time": time.time()}

    def _notif_is_image(self) -> bool:
        img = self._notif().get("image")
        return bool(img) and Path(img).exists()

    def show_image_card(self, path: Path, title: str = "Screenshot captured") -> None:
        self.show_notification("Screenshot", title, Path(path).name, force=True)
        if getattr(self, "_current_notification", None) is not None:
            self._current_notification["image"] = str(path)
            self._notif_thumb = None
        self.update()

    def _on_clipboard_image(self) -> bool:
        """Win+Shift+S style captures: a copied image becomes a screenshot card."""
        try:
            md = QApplication.clipboard().mimeData()
            if md is None or not md.hasImage() or md.hasText() or md.hasUrls():
                return False
            img = QApplication.clipboard().image()
            if img.isNull() or img.width() < 24 or img.height() < 24:
                return False
            key = (img.width(), img.height(), img.pixel(img.width() // 2, img.height() // 2))
            if key == getattr(self, "_last_clip_image_key", None):
                return False
            self._last_clip_image_key = key
            CLIP_DIR.mkdir(parents=True, exist_ok=True)
            path = CLIP_DIR / f"clip_{time.strftime('%Y%m%d_%H%M%S')}.png"
            img.save(str(path), "PNG")
            self.show_image_card(path, "Screenshot copied")
            return True
        except Exception:
            return False

    # ── geometry ──────────────────────────────────────────────────────────

    def _notif_buttons(self, w: int, h: int) -> List[Tuple[str, QRectF]]:
        keys = ["notif_copy", "notif_open", "notif_folder", "notif_dismiss"] if self._notif_is_image() \
            else ["notif_open", "notif_dismiss"]
        d = 30.0
        gap = 6.0
        x = w - 14.0 - d
        cy = (h - 4) / 2.0
        out = []
        for k in reversed(keys):
            out.append((k, QRectF(x, cy - d / 2.0, d, d)))
            x -= d + gap
        return list(reversed(out))

    def _notif_button_at(self, pos, w: int, h: int) -> Optional[str]:
        for k, r in self._notif_buttons(w, h):
            if r.adjusted(-3, -3, 3, 3).contains(QPointF(pos)):
                return k
        return None

    def _notif_handle_click(self, pos, w: int, h: int) -> bool:
        btn = self._notif_button_at(pos, w, h)
        n = self._notif()
        img = n.get("image")
        self._notification_dismiss_timer.stop()
        if btn == "notif_dismiss":
            pass
        elif btn == "notif_copy" and img:
            QApplication.clipboard().setImage(QImage(img))
            self._last_clip_image_key = None
            if hasattr(self, "show_system_hud"):
                self.show_system_hud("battery", text="📋 Copied to clipboard", duration=1.5)
        elif btn == "notif_folder" and img:
            try:
                subprocess.Popen(["explorer", "/select,", str(Path(img))])
            except Exception:
                pass
        elif img:  # open button or card body on a screenshot
            try:
                os.startfile(img)
            except Exception:
                pass
        else:
            self._activate_notification_app()
        self.switch_state(self.STATE_COMPACT)
        return True

    # ── painting ──────────────────────────────────────────────────────────

    def _notif_thumbnail(self, size: int) -> Optional[QPixmap]:
        img = self._notif().get("image")
        if not img:
            return None
        cache = getattr(self, "_notif_thumb", None)
        if cache and cache[0] == img:
            return cache[1]
        src = QImage(img)
        if src.isNull():
            return None
        scaled = src.scaled(size * 2, size * 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        pm = QPixmap.fromImage(scaled)
        self._notif_thumb = (img, pm)
        return pm

    def _draw_notif_icon(self, p: QPainter, kind: str, r: QRectF, col: QColor) -> None:
        p.save()
        pen = QPen(col, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        c = r.center()
        s = 5.0
        if kind == "notif_dismiss":
            p.drawLine(QPointF(c.x() - s * 0.8, c.y() - s * 0.8), QPointF(c.x() + s * 0.8, c.y() + s * 0.8))
            p.drawLine(QPointF(c.x() + s * 0.8, c.y() - s * 0.8), QPointF(c.x() - s * 0.8, c.y() + s * 0.8))
        elif kind == "notif_open":
            p.drawLine(QPointF(c.x() - s * 0.8, c.y() + s * 0.8), QPointF(c.x() + s * 0.8, c.y() - s * 0.8))
            p.drawLine(QPointF(c.x() - s * 0.1, c.y() - s * 0.8), QPointF(c.x() + s * 0.8, c.y() - s * 0.8))
            p.drawLine(QPointF(c.x() + s * 0.8, c.y() - s * 0.8), QPointF(c.x() + s * 0.8, c.y() + s * 0.1))
        elif kind == "notif_copy":
            p.drawRoundedRect(QRectF(c.x() - s * 0.4, c.y() - s * 0.4, s * 1.3, s * 1.3), 1.5, 1.5)
            p.drawRoundedRect(QRectF(c.x() - s * 0.9, c.y() - s * 0.9, s * 1.3, s * 1.3), 1.5, 1.5)
        elif kind == "notif_folder":
            path = QPainterPath()
            path.moveTo(c.x() - s, c.y() + s * 0.8)
            path.lineTo(c.x() - s, c.y() - s * 0.7)
            path.lineTo(c.x() - s * 0.2, c.y() - s * 0.7)
            path.lineTo(c.x() + s * 0.1, c.y() - s * 0.35)
            path.lineTo(c.x() + s, c.y() - s * 0.35)
            path.lineTo(c.x() + s, c.y() + s * 0.8)
            path.closeSubpath()
            p.drawPath(path)
        p.restore()

    def _draw_bell(self, p: QPainter, c: QPointF, col: QColor) -> None:
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        body = QPainterPath()
        body.moveTo(c.x() - 8, c.y() + 5)
        body.cubicTo(c.x() - 6, c.y() + 2, c.x() - 7, c.y() - 9, c.x(), c.y() - 9)
        body.cubicTo(c.x() + 7, c.y() - 9, c.x() + 6, c.y() + 2, c.x() + 8, c.y() + 5)
        body.closeSubpath()
        p.drawPath(body)
        p.drawEllipse(QPointF(c.x(), c.y() + 7.5), 2.4, 2.4)
        p.restore()

    def _paint_notification(self, p: QPainter, theme: dict, w: int, h: int) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        n = self._notif()
        app_name = str(n.get("app_name") or "Notification")
        title = str(n.get("title") or "")
        body = str(n.get("body") or "")
        accent, glyph = brand_for(app_name)
        is_img = self._notif_is_image()

        # ── left: thumbnail or app badge ─────────────────────────────────
        icon = QRectF(14.0, (h - 4 - 52) / 2.0, 52.0, 52.0)
        clip = QPainterPath()
        clip.addRoundedRect(icon, 14.0, 14.0)
        if is_img and self._notif_thumbnail(52) is not None:
            pm = self._notif_thumbnail(52)
            p.save()
            p.setClipPath(clip)
            sx = (pm.width() - icon.width() * 2) / 2.0
            sy = (pm.height() - icon.height() * 2) / 2.0
            p.drawPixmap(icon, pm, QRectF(sx, sy, icon.width() * 2, icon.height() * 2))
            p.restore()
            p.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(clip)
        else:
            g = QLinearGradient(icon.topLeft(), icon.bottomRight())
            g.setColorAt(0.0, accent.lighter(125))
            g.setColorAt(1.0, accent.darker(135))
            p.fillPath(clip, g)
            # soft top sheen
            sheen = QLinearGradient(icon.topLeft(), QPointF(icon.left(), icon.center().y()))
            sheen.setColorAt(0.0, QColor(255, 255, 255, 60))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillPath(clip, sheen)
            if glyph:
                p.setPen(QColor(255, 255, 255))
                p.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
                p.drawText(icon, Qt.AlignmentFlag.AlignCenter, glyph)
            else:
                self._draw_bell(p, icon.center(), QColor(255, 255, 255, 240))

        # ── right: action buttons ────────────────────────────────────────
        buttons = self._notif_buttons(w, h)
        hovered = getattr(self, "_hovered_btn", None)
        for key, r in buttons:
            hov = self._btn_hover_anim.get(key, 0.0) if hasattr(self, "_btn_hover_anim") else (1.0 if hovered == key else 0.0)
            is_primary = key in ("notif_open", "notif_copy") and key == buttons[0][0]
            bg = QColor(accent) if is_primary else QColor(255, 255, 255)
            bg.setAlpha(int((70 if is_primary else 22) + 60 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawEllipse(r)
            self._draw_notif_icon(p, key, r, QColor(255, 255, 255, 235 if key != "notif_dismiss" else 190))

        # ── middle: text ─────────────────────────────────────────────────
        tx = icon.right() + 12.0
        tw = int(buttons[0][1].left() - 10.0 - tx)
        top = icon.top() - 1.0

        f_app = QFont("Segoe UI", 7, QFont.Weight.Bold)
        f_app.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
        p.setFont(f_app)
        fm_app = QFontMetrics(f_app)
        app_txt = fm_app.elidedText(app_name.upper(), Qt.TextElideMode.ElideRight, int(tw * 0.7))
        p.setPen(accent.lighter(115))
        p.drawText(QRectF(tx, top, tw, 13), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, app_txt)
        when = relative_time(float(n.get("time", time.time())))
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(QColor(150, 150, 160))
        p.drawText(QRectF(tx + fm_app.horizontalAdvance(app_txt) + 6, top, 80, 13),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"·  {when}")

        f_title = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        p.setFont(f_title)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(tx, top + 14, tw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f_title).elidedText(title or app_name, Qt.TextElideMode.ElideRight, tw))

        f_body = QFont("Segoe UI", 8)
        p.setFont(f_body)
        p.setPen(QColor(200, 200, 210, 215))
        lines = wrap_two_lines(QFontMetrics(f_body), body, tw)
        for i, line in enumerate(lines):
            p.drawText(QRectF(tx, top + 32 + i * 13, tw, 13), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)

        # ── bottom: auto-dismiss countdown ───────────────────────────────
        timer = getattr(self, "_notification_dismiss_timer", None)
        if timer is not None and timer.isActive():
            frac = max(0.0, min(1.0, timer.remainingTime() / float(NOTIF_DISMISS_MS)))
            track = QRectF(22.0, h - 6.0, w - 44.0, 2.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRoundedRect(track, 1, 1)
            bar = QColor(accent)
            bar.setAlpha(170)
            p.setBrush(bar)
            p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * frac, 2.0), 1, 1)
        p.restore()
