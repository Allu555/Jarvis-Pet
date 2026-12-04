"""
Live Activity: browser downloads in the Origin Island.

  • Download starts  → island pops a live card (name, size, speed, shimmer bar)
  • While downloading → compact pill shows a thin animated progress shimmer
  • Download finishes → "Download complete" card with Open / Show-in-folder
  • File Explorer copy / move → live card and a real % bar on the pill
    (see copy_watcher.py); a short "Copy complete" card when it ends

Mixed into ``OriginIsland``; keeps the 12k-line island file to small hooks.
"""

from __future__ import annotations

import math
import os
import subprocess
import time
from typing import List, Optional

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen)

from copy_watcher import CopyEvent, CopyOp, CopyTracker, bring_to_front
from download_watcher import ActiveDownload, DownloadEvent, DownloadTracker, format_bytes

ACCENT_ACTIVE = QColor(64, 156, 255)    # download blue
ACCENT_DONE = QColor(48, 209, 88)       # success green
CARD_ACTIVE_MS = 4500                   # live card shown when a download starts
CARD_DONE_MS = 8000                     # completion card auto-dismiss
ACCENT_COPY = QColor(175, 130, 255)     # file copy violet
CARD_COPY_DONE_MS = 3500


class DownloadActivityMixin:
    STATE_DOWNLOAD = "download"

    # ── lifecycle ────────────────────────────────────────────────────────────

    def _init_download_activity(self):
        self._dl_tracker: Optional[DownloadTracker] = None
        self._dl_done: Optional[DownloadEvent] = None
        self._dl_view = "active"            # "active" | "done" | "copy" | "copy_done"
        self._copy_tracker = CopyTracker()
        self._copy_done: Optional[CopyOp] = None
        self._dl_card_timer = QTimer(self)
        self._dl_card_timer.setSingleShot(True)
        self._dl_card_timer.timeout.connect(self._dl_dismiss_card)
        try:
            self._dl_tracker = DownloadTracker()
        except Exception as e:
            print(f"[OriginIsland] Download tracker unavailable: {e}")
        self._dl_poll_timer = QTimer(self)
        self._dl_poll_timer.timeout.connect(self._dl_poll)
        self._dl_poll_timer.start(1000)

    @property
    def _dl_active(self) -> List[ActiveDownload]:
        return list(self._dl_tracker.active.values()) if self._dl_tracker else []

    @property
    def _copy_active(self) -> List[CopyOp]:
        return list(self._copy_tracker.active.values())

    def _dl_needs_anim(self) -> bool:
        return (bool(self._dl_active) or bool(self._copy_active)) \
            and self._state in (self.STATE_COMPACT, self.STATE_DOWNLOAD)

    def _dl_poll(self):
        self._copy_poll()
        try:
            events = self._dl_tracker.poll() if self._dl_tracker else []
        except Exception:
            return
        for ev in events:
            if ev.kind == "started":
                self._dl_on_started(ev)
            elif ev.kind == "completed":
                self._dl_on_completed(ev)
            elif ev.kind == "cancelled" and self._state == self.STATE_DOWNLOAD \
                    and self._dl_view == "active" and not self._dl_active:
                self._dl_dismiss_card()
        if self._dl_active or self._state == self.STATE_DOWNLOAD:
            self._wake_timer()

    # ── File Explorer copies ─────────────────────────────────────────────────

    def _copy_poll(self):
        try:
            events = self._copy_tracker.poll()
        except Exception:
            return
        for ev in events:
            if ev.kind == "started":
                if self._state in (self.STATE_COMPACT, self.STATE_DOWNLOAD) and not self._is_hovered \
                        and not (self._dl_active and self._state == self.STATE_DOWNLOAD):
                    self._dl_view = "copy"
                    self._dl_show_card(CARD_ACTIVE_MS)
            elif ev.kind == "completed":
                self._copy_done = ev.op
                try:
                    from island_events import island_bus
                    island_bus().emit("copy_done", "")
                except Exception:
                    pass
                if self._state in (self.STATE_COMPACT, self.STATE_DOWNLOAD) and not self._copy_active:
                    self._dl_view = "copy_done"
                    self._dl_show_card(CARD_COPY_DONE_MS)
            elif ev.kind == "cancelled" and self._state == self.STATE_DOWNLOAD \
                    and self._dl_view == "copy" and not self._copy_active:
                self._dl_dismiss_card()
        if self._copy_active:
            self._wake_timer()
            self.update()
        elif events and self._state == self.STATE_COMPACT and getattr(self, "_auto_retract", True)                 and not getattr(self, "_is_retracted", False) and not self._live_progress_showing():
            self._retract_timer.start(2500)        # last transfer ended: tuck away again

    def _dl_on_started(self, ev: DownloadEvent):
        # Don't yank the user out of a tab they're actively using
        if self._state not in (self.STATE_COMPACT, self.STATE_DOWNLOAD) or self._is_hovered:
            return
        self._dl_view = "active"
        self._dl_show_card(CARD_ACTIVE_MS)

    def _dl_on_completed(self, ev: DownloadEvent):
        self._dl_done = ev
        try:
            from island_events import island_bus
            island_bus().emit("download_done", ev.name)
        except Exception:
            pass
        if self._state not in (self.STATE_COMPACT, self.STATE_DOWNLOAD, self.STATE_NOTIFICATION) \
                and self._is_hovered:
            return
        self._dl_view = "done"
        self._dl_show_card(CARD_DONE_MS)
        try:
            self.trigger_pet_emotion("happy")
        except Exception:
            pass

    def _dl_show_card(self, ms: int):
        dnd = getattr(self, "_focus_dnd", None)
        if dnd and dnd():                       # Focus mode: no pop-ups
            if self._dl_view in ("done", "copy_done"):
                self._focus.suppressed += 1
            return
        # Pop out of the tucked-away (retracted) handle so the card is visible
        if getattr(self, "_is_retracted", False):
            self.unretract()
        self.switch_state(self.STATE_DOWNLOAD)
        self._dl_card_timer.start(ms)

    def _dl_dismiss_card(self):
        if self._state == self.STATE_DOWNLOAD:
            self._dl_back_to_compact()

    def _dl_back_to_compact(self):
        self.switch_state(self.STATE_COMPACT)
        # Tuck away again like a normal collapse would
        if (getattr(self, "_auto_retract", True) and not self._is_hovered
                and not getattr(self, "_pinned", False)
                and not self._live_progress_showing()
                and not self._is_genuine_music_playing()):
            self._retract_timer.start(2500)

    # ── actions ──────────────────────────────────────────────────────────────

    def _dl_open_file(self):
        if self._dl_done and os.path.exists(self._dl_done.path):
            try:
                os.startfile(self._dl_done.path)
            except OSError:
                self._dl_show_in_folder()

    def _dl_show_in_folder(self):
        path = self._dl_done.path if self._dl_done else ""
        try:
            if path and os.path.exists(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif self._dl_tracker:
                os.startfile(self._dl_tracker.folder)
        except OSError:
            pass

    # ── hit testing / clicks ─────────────────────────────────────────────────

    def _dl_button_rects(self, w: int, h: int):
        top = (h - 36) / 2.0
        return QRectF(w - 74.0, top, 32.0, 36.0), QRectF(w - 38.0, top, 28.0, 36.0)

    def _dl_button_at(self, pos: QPoint) -> Optional[str]:
        b1, b2 = self._dl_button_rects(self._content_w(), self.height())
        if self._dl_view in ("copy", "copy_done"):
            if b2.contains(pos.x(), pos.y()):
                return "dl_dismiss"
            if b1.contains(pos.x(), pos.y()) and self._dl_view == "copy":
                return "copy_show"
            return None
        if b1.contains(pos.x(), pos.y()):
            return "dl_open" if self._dl_view == "done" else "dl_folder"
        if b2.contains(pos.x(), pos.y()):
            return "dl_folder" if self._dl_view == "done" else "dl_dismiss"
        return None

    def _dl_handle_click(self, pos: QPoint) -> bool:
        btn = self._dl_button_at(pos)
        w, h = self._content_w(), self.height()
        if btn is None and 12 <= pos.x() <= w - 80 and 12 <= pos.y() <= h - 12:
            if self._dl_view == "copy":
                btn = "copy_show"
            elif self._dl_view == "copy_done":
                btn = "dl_dismiss"
            else:
                btn = "dl_open" if self._dl_view == "done" else "dl_folder"
        if btn is None:
            return False
        self._dl_card_timer.stop()
        if btn == "dl_open":
            self._dl_open_file()
        elif btn == "dl_folder":
            self._dl_show_in_folder()
        elif btn == "copy_show" and self._copy_active:
            bring_to_front(self._copy_active[0].hwnd)
        self._dl_back_to_compact()
        return True

    # ── painting ─────────────────────────────────────────────────────────────

    def _paint_download(self, p: QPainter, theme: dict, w: int, h: int):
        if self._dl_view in ("copy", "copy_done"):
            self._paint_copy(p, w, h)
            return
        done = self._dl_view == "done" and self._dl_done is not None
        active = self._dl_active
        if not done and not active:
            done = self._dl_done is not None
        accent = ACCENT_DONE if done else ACCENT_ACTIVE
        t = time.monotonic()

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Accent aura border (matches notification card style)
        aura = QLinearGradient(0, 0, w, 0)
        for stop, a in ((0.0, 70), (0.5, 160), (1.0, 70)):
            aura.setColorAt(stop, QColor(accent.red(), accent.green(), accent.blue(), a))
        p.setPen(QPen(QBrush(aura), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 18.0, 18.0)

        # Icon squircle
        icon = QRectF(14.0, (h - 48) / 2.0, 48.0, 48.0)
        g = QLinearGradient(icon.topLeft(), icon.bottomRight())
        g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 230))
        g.setColorAt(1.0, QColor(max(0, accent.red() - 40), max(0, accent.green() - 40),
                                 max(0, accent.blue() - 40), 245))
        p.setBrush(QBrush(g))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(icon, 13.0, 13.0)
        if done:
            self._dl_draw_check(p, icon)
        else:
            self._dl_draw_arrow(p, icon, t)

        text_x = 72
        max_text_w = max(100, w - 160)

        if done:
            ev = self._dl_done
            label, title = "DOWNLOAD COMPLETE", ev.name
            detail = f"{format_bytes(ev.size)}  •  Saved to Downloads"
        else:
            first = active[0]
            label = "DOWNLOADING" + (f"  •  {len(active)} files" if len(active) > 1 else "")
            title = first.display_name
            speed = f"  •  {format_bytes(first.speed)}/s" if first.speed > 1024 else ""
            detail = f"{format_bytes(first.size)}{speed}"

        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.setPen(accent)
        p.drawText(text_x, 26, label)

        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(text_x, 46, QFontMetrics(p.font()).elidedText(
            title, Qt.TextElideMode.ElideMiddle, max_text_w))

        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor(210, 210, 220, 200))
        p.drawText(text_x, 63, QFontMetrics(p.font()).elidedText(
            detail, Qt.TextElideMode.ElideRight, max_text_w))

        if not done:
            self._dl_draw_shimmer(p, QRectF(text_x, h - 11.0, max_text_w, 3.0), accent, t)

        # Buttons
        b1, b2 = self._dl_button_rects(w, h)
        labels = ("↗", "📁") if done else ("📁", "✕")
        for rect, txt, alpha in ((b1, labels[0], 24), (b2, labels[1], 16)):
            p.setBrush(QColor(255, 255, 255, alpha))
            p.setPen(QPen(QColor(255, 255, 255, alpha + 14), 0.8))
            p.drawRoundedRect(rect, 10.0, 10.0)
            if txt == "📁":
                p.setFont(QFont("Segoe UI Emoji", 11))
            else:
                p.setFont(QFont("Segoe UI", 12 if txt == "↗" else 10, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255, 235))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)

        p.restore()

    def _paint_download_compact_overlay(self, p: QPainter, w: int, h: int):
        """Thin progress line along the bottom of the compact pill (download shimmer / copy %)."""
        copies = self._copy_active
        if not (self._dl_active or copies) or getattr(self, "_is_retracted", False) or h < 24:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        span = w * 0.5
        r = QRectF((w - span) / 2.0, h - 4.0, span, 2.0)
        if self._dl_active:
            self._dl_draw_shimmer(p, r, ACCENT_ACTIVE, time.monotonic())
        else:
            self._dl_draw_bar(p, r, ACCENT_COPY, min(op.percent or 0 for op in copies) / 100.0)
        p.restore()

    def _paint_copy(self, p: QPainter, w: int, h: int):
        copies = self._copy_active
        done = self._dl_view == "copy_done" or not copies
        accent = ACCENT_DONE if done else ACCENT_COPY
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        aura = QLinearGradient(0, 0, w, 0)
        for stop, a in ((0.0, 70), (0.5, 160), (1.0, 70)):
            aura.setColorAt(stop, QColor(accent.red(), accent.green(), accent.blue(), a))
        p.setPen(QPen(QBrush(aura), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 18.0, 18.0)

        icon = QRectF(14.0, (h - 48) / 2.0, 48.0, 48.0)
        g = QLinearGradient(icon.topLeft(), icon.bottomRight())
        g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 230))
        g.setColorAt(1.0, QColor(max(0, accent.red() - 40), max(0, accent.green() - 40),
                                 max(0, accent.blue() - 40), 245))
        p.setBrush(QBrush(g))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(icon, 13.0, 13.0)
        if done:
            self._dl_draw_check(p, icon)
        else:
            self._copy_draw_pages(p, icon, time.monotonic())

        text_x, max_text_w = 72, max(100, w - 160)
        if done:
            label, title, detail, frac = "TRANSFER COMPLETE", "Files copied", "File Explorer is done", None
        else:
            op = copies[0]
            pct = op.percent or 0
            label = "COPYING FILES" + (f"  •  {len(copies)} transfers" if len(copies) > 1 else "")
            title = f"{pct}% complete"
            left = op.seconds_left()
            if left is None:
                detail = "Working it out…"
            elif left < 60:
                detail = f"About {max(1, int(left))} s left"
            else:
                detail = f"About {int(left // 60)} min {int(left % 60)} s left"
            frac = pct / 100.0
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.setPen(accent)
        p.drawText(text_x, 26, label)
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(text_x, 46, title)
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor(210, 210, 220, 200))
        p.drawText(text_x, 63, QFontMetrics(p.font()).elidedText(detail, Qt.TextElideMode.ElideRight, max_text_w))
        if frac is not None:
            self._dl_draw_bar(p, QRectF(text_x, h - 11.0, max_text_w, 3.0), accent, frac)

        b1, b2 = self._dl_button_rects(w, h)
        buttons = ((b2, "✕", 16),) if done else ((b1, "↗", 24), (b2, "✕", 16))
        for rect, txt, alpha in buttons:
            p.setBrush(QColor(255, 255, 255, alpha))
            p.setPen(QPen(QColor(255, 255, 255, alpha + 14), 0.8))
            p.drawRoundedRect(rect, 10.0, 10.0)
            p.setFont(QFont("Segoe UI", 12 if txt == "↗" else 10, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255, 235))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)
        p.restore()

    # ── drawing helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _dl_draw_shimmer(p: QPainter, r: QRectF, accent: QColor, t: float):
        track = QPainterPath()
        track.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.fillPath(track, QColor(255, 255, 255, 34))
        # Indeterminate: a soft glowing segment sweeping left → right
        phase = (t * 0.7) % 1.0
        seg_w = r.width() * 0.35
        x = r.left() - seg_w + phase * (r.width() + seg_w)
        g = QLinearGradient(x, 0, x + seg_w, 0)
        g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        g.setColorAt(0.5, QColor(accent.red(), accent.green(), accent.blue(), 255))
        g.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        p.save()
        p.setClipPath(track)
        p.fillRect(QRectF(x, r.top(), seg_w, r.height()), QBrush(g))
        p.restore()

    @staticmethod
    def _dl_draw_bar(p: QPainter, r: QRectF, accent: QColor, frac: float):
        track = QPainterPath()
        track.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.fillPath(track, QColor(255, 255, 255, 34))
        frac = max(0.0, min(1.0, frac))
        if frac > 0:
            fill = QPainterPath()
            fr = QRectF(r.left(), r.top(), max(r.height(), r.width() * frac), r.height())
            fill.addRoundedRect(fr, r.height() / 2, r.height() / 2)
            p.fillPath(fill, accent)

    @staticmethod
    def _copy_draw_pages(p: QPainter, r: QRectF, t: float):
        """Two sheets, the front one sliding across: a file being copied."""
        cx, cy = r.center().x(), r.center().y()
        slide = (math.sin(t * 3.0) + 1.0) * 2.5
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 150), 2.0, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(cx - 11, cy - 12, 15, 19), 2.5, 2.5)
        p.setBrush(QColor(255, 255, 255, 245))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(cx - 5 + slide, cy - 6, 15, 19), 2.5, 2.5)

    @staticmethod
    def _dl_draw_arrow(p: QPainter, r: QRectF, t: float):
        cx, cy = r.center().x(), r.center().y()
        bob = math.sin(t * 4.0) * 2.5
        pen = QPen(QColor(255, 255, 255, 245), 2.6, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        top, tip = cy - 11 + bob, cy + 5 + bob
        p.drawLine(int(cx), int(top), int(cx), int(tip))
        path = QPainterPath()
        path.moveTo(cx - 7, tip - 7)
        path.lineTo(cx, tip)
        path.lineTo(cx + 7, tip - 7)
        p.drawPath(path)
        p.drawLine(int(cx - 11), int(cy + 13), int(cx + 11), int(cy + 13))

    @staticmethod
    def _dl_draw_check(p: QPainter, r: QRectF):
        cx, cy = r.center().x(), r.center().y()
        pen = QPen(QColor(255, 255, 255, 250), 3.2, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(cx - 10, cy + 1)
        path.lineTo(cx - 3, cy + 8)
        path.lineTo(cx + 11, cy - 8)
        p.drawPath(path)
