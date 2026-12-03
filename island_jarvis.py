"""
JARVIS cards on the Origin Island.

  • Approve / Deny – before a risky action (deleting a file, a dangerous shell
    command) JARVIS asks here as well as out loud; the first answer wins. The
    reply goes straight back to the waiting JARVIS process over a private UDP
    port named in the request (see jarvis/pet_bridge.py → ConfirmRequest).
  • Reminders – shown as a notification card (they get through Focus mode,
    since the user asked for them).

Mixed into ``OriginIsland``.
"""

from __future__ import annotations

import json
import math
import socket
import time
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

STATE_CONFIRM = "confirm"
CONFIRM_SIZE = (420, 112)
CONFIRM_TIMEOUT = 25.0                  # matches safety.ask_confirmation
WARN = QColor(255, 159, 10)             # amber
APPROVE = QColor(255, 69, 58)           # risky action: red-ish approve


class JarvisCardsMixin:

    def _init_jarvis_cards(self):
        self._confirm: Optional[dict] = None
        self._confirm_timer = QTimer(self)
        self._confirm_timer.setSingleShot(True)
        self._confirm_timer.timeout.connect(lambda: self._confirm_answer(False, timed_out=True))

    # ── requests from JARVIS (via the pet bridge) ───────────────────────────

    def show_jarvis_confirm(self, payload: str):
        try:
            data = json.loads(payload)
            req = {"id": str(data["id"]), "q": str(data.get("q", "")).strip(),
                   "port": int(data["port"]), "t0": time.monotonic()}
        except (ValueError, KeyError, TypeError):
            return
        if not (1024 <= req["port"] <= 65535):
            return
        self._confirm = req
        if getattr(self, "_is_retracted", False):
            self.unretract()
        self._collapse_timer.stop()
        self._retract_timer.stop()
        self.switch_state(STATE_CONFIRM)
        self._confirm_timer.start(int(CONFIRM_TIMEOUT * 1000))
        self._wake_timer()

    def dismiss_jarvis_confirm(self, payload: str):
        """JARVIS got its answer (maybe by voice): close the card."""
        try:
            cid = str(json.loads(payload).get("id"))
        except (ValueError, AttributeError):
            return
        if self._confirm and self._confirm["id"] == cid:
            self._confirm = None
            self._confirm_timer.stop()
            if self._state == STATE_CONFIRM:
                self.switch_state(self.STATE_COMPACT)

    def show_jarvis_reminder(self, message: str):
        self.show_notification("JARVIS", "⏰ Reminder", message, force=True)

    # ── answering ────────────────────────────────────────────────────────────

    def _confirm_answer(self, approved: bool, timed_out: bool = False):
        req, self._confirm = self._confirm, None
        self._confirm_timer.stop()
        if req and not timed_out:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.sendto(json.dumps({"id": req["id"], "approved": bool(approved)}).encode("utf-8"),
                             ("127.0.0.1", req["port"]))
            except OSError:
                pass
        if self._state == STATE_CONFIRM:
            self.switch_state(self.STATE_COMPACT)

    def _confirm_active(self) -> bool:
        return self._confirm is not None and self._state == STATE_CONFIRM

    # ── layout / hit test ────────────────────────────────────────────────────

    def _confirm_buttons(self, w: int, h: int):
        bw, bh = 92.0, 28.0
        y = h - bh - 14.0
        approve = QRectF(w - 16.0 - bw, y, bw, bh)
        deny = QRectF(approve.x() - 8.0 - bw, y, bw, bh)
        return deny, approve

    def _confirm_button_at(self, pos: QPoint, w: int, h: int) -> Optional[str]:
        deny, approve = self._confirm_buttons(w, h)
        pt = QPointF(pos)
        if approve.adjusted(-3, -3, 3, 3).contains(pt):
            return "confirm_approve"
        if deny.adjusted(-3, -3, 3, 3).contains(pt):
            return "confirm_deny"
        return None

    def _confirm_handle_click(self, pos: QPoint) -> bool:
        btn = self._confirm_button_at(pos, self._content_w(), self.height())
        if btn == "confirm_approve":
            self._confirm_answer(True)
            return True
        if btn == "confirm_deny":
            self._confirm_answer(False)
            return True
        return False

    # ── painting ─────────────────────────────────────────────────────────────

    def _paint_confirm(self, p: QPainter, theme: dict, w: int, h: int):
        req = self._confirm or {"q": "", "t0": time.monotonic()}
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.fillPath(self._content_body_path(w, h, self._corner_radius, self._is_flush_notch()),
                   self._get_background_color())

        # Pulsing shield badge
        cx, cy = 36.0, 34.0
        pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 4.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(WARN.red(), WARN.green(), WARN.blue(), int(40 + 30 * pulse)))
        p.drawEllipse(QPointF(cx, cy), 18.0, 18.0)
        shield = QPainterPath()
        shield.moveTo(cx, cy - 10)
        shield.lineTo(cx + 8, cy - 6.5)
        shield.lineTo(cx + 8, cy + 0.5)
        shield.quadTo(cx + 7, cy + 7, cx, cy + 10.5)
        shield.quadTo(cx - 7, cy + 7, cx - 8, cy + 0.5)
        shield.lineTo(cx - 8, cy - 6.5)
        shield.closeSubpath()
        p.setBrush(WARN)
        p.drawPath(shield)
        p.setPen(QPen(QColor(30, 18, 0), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy - 4.5), QPointF(cx, cy + 1.5))
        p.drawPoint(QPointF(cx, cy + 5.0))

        # Text
        p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.Bold))
        p.setPen(WARN)
        p.drawText(QRectF(64, 12, w - 80, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "JARVIS NEEDS YOUR OK")
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255, 240))
        q_rect = QRectF(64, 28, w - 80, 36)
        fm = p.fontMetrics()
        text = req["q"]
        # two lines max, elided
        words, lines, cur = text.split(), [], ""
        for wd in words:
            trial = (cur + " " + wd).strip()
            if fm.horizontalAdvance(trial) <= q_rect.width():
                cur = trial
            else:
                lines.append(cur)
                cur = wd
                if len(lines) == 2:
                    break
        if len(lines) < 2 and cur:
            lines.append(cur)
        if len(lines) == 2 and fm.horizontalAdvance(" ".join(words)) > 2 * q_rect.width():
            lines[1] = fm.elidedText(lines[1] + " …", Qt.TextElideMode.ElideRight, int(q_rect.width()))
        for i, ln in enumerate(lines[:2]):
            p.drawText(QRectF(q_rect.x(), q_rect.y() + i * 17, q_rect.width(), 17),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, ln)

        # Buttons
        deny, approve = self._confirm_buttons(w, h)
        for rect, key, label, filled in ((deny, "confirm_deny", "Deny", False),
                                         (approve, "confirm_approve", "Approve", True)):
            hov = self._btn_hover_anim.get(key, 0.0)
            prs = self._btn_press_anim.get(key, 0.0)
            p.save()
            sc = (1.0 + 0.04 * hov) * (1.0 - 0.08 * prs)
            p.translate(rect.center())
            p.scale(sc, sc)
            p.translate(-rect.center())
            if filled:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(APPROVE.red(), APPROVE.green(), APPROVE.blue(), int(205 + 50 * hov)))
                txt = QColor(255, 255, 255)
            else:
                p.setPen(QPen(QColor(255, 255, 255, int(40 + 60 * hov)), 1.0))
                p.setBrush(QColor(255, 255, 255, int(20 + 26 * hov)))
                txt = QColor(255, 255, 255, 235)
            p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
            p.setFont(QFont("Segoe UI", 8.5, QFont.Weight.Bold))
            p.setPen(txt)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            p.restore()

        # Time left (a deny happens when it runs out)
        left = max(0.0, 1.0 - (time.monotonic() - req["t0"]) / CONFIRM_TIMEOUT)
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(theme["text_secondary"])
        p.drawText(QRectF(64, deny.y(), deny.x() - 72, deny.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   f"or say yes / no · {int(math.ceil(left * CONFIRM_TIMEOUT))}s")
        track = QRectF(24, h - 5.0, w - 48, 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 22))
        p.drawRoundedRect(track, 1, 1)
        p.setBrush(WARN)
        p.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * left, track.height()), 1, 1)
        p.restore()
