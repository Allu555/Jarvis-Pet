"""
Desktop Search: find any file in your Desktop Sections by typing.

A frosted-glass bar drops in at the top of the screen (Win+Alt+F, the magnifier
in a section's title, Ctrl+F, or just start typing on a section). As you type:
  • the best matches are listed with their icon, type, size and age, the
    matching letters highlighted, and the section they live in
  • on the desktop, matching files glow, the rest fade, boxes with no match
    dim, and a rolled-up box that holds a match opens
  • chips under the bar narrow the list to one section (Tab cycles them)
  • ↑↓ picks a result and shows it in its box; Enter opens it, Ctrl+Enter
    shows it in File Explorer, right-click gives the usual file menu, Esc closes
With nothing typed it shows your most recently changed desktop files.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes as wt
from typing import List, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QLinearGradient,
                           QPainter, QPainterPath, QPalette, QPen, QRadialGradient)
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

import desktop_sections as ds

W = 640
BAR_H = 62
CHIPS_H = 40
LIST_HEAD = 28
ROW_H = 54
MAX_ROWS = 7
FOOT_H = 36
EMPTY_H = 132
ICON = 32
DEFAULT_ACCENT = QColor(139, 92, 246)

KIND_NAMES = {"app": "Shortcut", "folder": "Folder", "document": "Document", "code": "Code file",
              "image": "Picture", "video": "Video", "audio": "Music", "archive": "Archive",
              "system": "Windows", "other": "File"}


def human_size(n: int) -> str:
    size = float(max(0, n))
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "bytes" else f"{size:.1f} {unit}".replace(".0 ", " ")
        size /= 1024
    return ""


def ago(ts: float, now: Optional[float] = None) -> str:
    if not ts:
        return ""
    d = max(0.0, (now if now is not None else time.time()) - ts)
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 2 * 86400:
        return "yesterday"
    if d < 30 * 86400:
        return f"{int(d // 86400)} days ago"
    return time.strftime("%d %b %Y", time.localtime(ts))


def describe(it: ds.DeskItem) -> str:
    """The grey line under a result: type · size · when it changed."""
    if it.kind == "system":
        return "Windows"
    ext = os.path.splitext(it.name)[1].lstrip(".").upper()
    kind = KIND_NAMES.get(it.kind, "File")
    if ext and it.kind not in ("app", "folder"):
        kind = f"{ext} {kind.lower()}" if it.kind != "other" else f"{ext} file"
    parts = [kind]
    if not it.is_dir and it.kind != "app":
        parts.append(human_size(it.size))
    parts.append(ago(it.mtime))
    return "  ·  ".join(p for p in parts if p)


class DesktopSearch(QWidget):
    def __init__(self, mgr: "ds.DesktopSections"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.mgr = mgr
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Desktop Search")
        self.setMouseTracking(True)
        self.setFont(ds._font(9))
        self._glass = False
        self.results: List[Tuple[ds.DeskItem, str, int]] = []
        self._all: List[Tuple[ds.DeskItem, str, int]] = []
        self.mode = "recent"              # "recent" | "results" | "empty"
        self.filter = ""                  # a section id, or "" for all
        self.sel = 0
        self.top = 0                      # first row shown
        self.hover = -1
        self._hover_chip: Optional[str] = None
        self._clear_hover = False
        self._chip_rects: List[Tuple[QRectF, str]] = []
        self._menu_open = False
        self._open_at = 0.0
        self._rows_at = 0.0
        self._sel_y = -1.0
        self._acc = QColor(DEFAULT_ACCENT)
        self._last_t = time.monotonic()
        self._anim = QTimer(self)
        self._anim.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim.timeout.connect(self._tick)

        self.edit = QLineEdit(self)
        self.edit.setFrame(False)
        self.edit.setFont(ds._font(13.5))
        self.edit.setPlaceholderText("Search your desktop")
        self.edit.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.edit.setStyleSheet("QLineEdit { background: transparent; border: none; padding: 0; "
                                "color: white; selection-background-color: rgba(139, 92, 246, 170); }")
        pal = self.edit.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(255, 255, 255, 105))
        self.edit.setPalette(pal)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)
        self.resize(W, self._wanted_height())

    # ── showing ──────────────────────────────────────────────────────────────

    def popup(self, text: str = ""):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        first = not self.isVisible()
        self.filter = ""
        if self.edit.text() == text:
            self._on_text(text)
        else:
            self.edit.setText(text)
        if first:
            self.move(area.center().x() - W // 2, area.top() + int(area.height() * 0.14))
            self._open_at = time.monotonic()
            self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.SetForegroundWindow(wt.HWND(int(self.winId())))
            except Exception:
                pass
        self.edit.setFocus()
        self.edit.deselect()
        self.edit.end(False)
        self._kick()

    def showEvent(self, e):
        super().showEvent(e)
        if not self._glass and sys.platform == "win32":
            self._glass = ds._enable_glass(int(self.winId()))

    def hideEvent(self, e):
        super().hideEvent(e)
        self._anim.stop()
        if self.mgr.query:
            self.mgr.set_query("")

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and not self._menu_open:
            QTimer.singleShot(80, self._hide_if_inactive)

    def _hide_if_inactive(self):
        if self.isVisible() and not self.isActiveWindow() and not self._menu_open:
            self.hide()

    # ── results ──────────────────────────────────────────────────────────────

    def _on_text(self, text: str):
        self.mgr.set_query(text)
        self.filter = ""
        self.requery(keep=False)

    def requery(self, keep: bool = True):
        """Search again (the text changed, or files on the desktop did)."""
        old = self.results[self.sel][0].key if keep and 0 <= self.sel < len(self.results) else ""
        text = self.edit.text().strip()
        if text:
            self._all = self.mgr.search(text)
            self.mode = "results" if self._all else "empty"
        else:
            self._all = self.mgr.recent(6)
            self.mode = "recent"
        if self.filter and not any(g == self.filter for _i, g, _s in self._all):
            self.filter = ""
        self.results = [r for r in self._all if not self.filter or r[1] == self.filter]
        self.sel = next((n for n, r in enumerate(self.results) if r[0].key == old), 0)
        self.top = max(0, min(self.top if keep else 0, len(self.results) - MAX_ROWS))
        self._ensure_sel_visible()
        if not keep:
            self._rows_at = time.monotonic()
            self._sel_y = -1.0
        self.resize(W, self._wanted_height())
        self._kick()

    def chip_groups(self) -> List[Tuple[str, int]]:
        """(section id, matches) for the chips; only worth showing with two or more sections."""
        if self.mode != "results":
            return []
        counts = {}
        for _it, gid, _s in self._all:
            counts[gid] = counts.get(gid, 0) + 1
        order = [g["id"] for g in self.mgr.cfg["groups"] if g["id"] in counts]
        return [(gid, counts[gid]) for gid in order] if len(order) > 1 else []

    def set_filter(self, gid: str):
        self.filter = gid
        self.results = [r for r in self._all if not gid or r[1] == gid]
        self.sel, self.top = 0, 0
        self._rows_at = time.monotonic()
        self.resize(W, self._wanted_height())
        self._reveal_sel(flash=False)
        self._kick()

    def _visible_rows(self) -> int:
        return min(MAX_ROWS, len(self.results))

    def _list_top(self) -> int:
        return BAR_H + (CHIPS_H if self.chip_groups() else 0)

    def _row_y(self, i: int) -> float:
        return self._list_top() + LIST_HEAD + (i - self.top) * ROW_H

    def _wanted_height(self) -> int:
        h = self._list_top()
        if self.mode == "empty":
            h += EMPTY_H
        elif self.results:
            h += LIST_HEAD + self._visible_rows() * ROW_H + 6
        return h + FOOT_H

    def _ensure_sel_visible(self):
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + MAX_ROWS:
            self.top = self.sel - MAX_ROWS + 1

    def _move(self, d: int):
        if not self.results:
            return
        self.sel = max(0, min(len(self.results) - 1, self.sel + d))
        self._ensure_sel_visible()
        self._reveal_sel()
        self._kick()

    def _reveal_sel(self, flash: bool = True):
        if 0 <= self.sel < len(self.results):
            self.mgr.reveal(self.results[self.sel][0], select=True, flash=flash)

    def accent_of(self, gid: str) -> QColor:
        if gid:
            return self.mgr.accent_for(self.mgr.group(gid))
        c = self.mgr.cfg.get("all_color")
        return QColor(*c) if c else QColor(DEFAULT_ACCENT)

    # ── actions ──────────────────────────────────────────────────────────────

    def activate(self, i: int, how: str = "open"):
        if not (0 <= i < len(self.results)):
            return
        it = self.results[i][0]
        sec = self.mgr.reveal(it, select=True, flash=True)
        if how == "folder":
            if it.kind != "system":
                self.mgr.show_in_folder(it)
        else:
            if sec is not None:
                sec._bounces[it.key] = time.monotonic()
                sec._kick()
            self.mgr.open_items([it])
        self.hide()

    def _row_menu(self, i: int, pos):
        it, gid, _s = self.results[i]
        sec = self.mgr.sections.get(gid)
        if sec is None:
            return
        acc = self.accent_of(gid)
        menu = ds._styled_menu(self, acc)
        self.mgr.populate_item_menu(menu, sec, [it])
        ds._style_submenus(menu, acc)
        self._menu_open = True
        try:
            menu.exec(pos)
        finally:
            self._menu_open = False
        if self.isVisible():
            self.activateWindow()
            self.edit.setFocus()

    # ── keys and mouse ───────────────────────────────────────────────────────

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.Type.KeyPress:
            k, mods = e.key(), e.modifiers()
            if k == Qt.Key.Key_Down:
                self._move(1)
            elif k == Qt.Key.Key_Up:
                self._move(-1)
            elif k == Qt.Key.Key_PageDown:
                self._move(MAX_ROWS)
            elif k == Qt.Key.Key_PageUp:
                self._move(-MAX_ROWS)
            elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.activate(self.sel, "folder" if mods & Qt.KeyboardModifier.ControlModifier else "open")
            elif k == Qt.Key.Key_Escape:
                if self.edit.text():
                    self.edit.clear()
                else:
                    self.hide()
            elif k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                chips = [""] + [g for g, _n in self.chip_groups()]
                if len(chips) > 1:
                    step = -1 if k == Qt.Key.Key_Backtab else 1
                    self.set_filter(chips[(chips.index(self.filter) + step) % len(chips)]
                                    if self.filter in chips else "")
            else:
                return False
            return True
        return super().eventFilter(obj, e)

    def _row_at(self, pos: QPointF) -> int:
        if not self.results or self.mode == "empty":
            return -1
        y0 = self._list_top() + LIST_HEAD
        if pos.y() < y0 or pos.x() < 8 or pos.x() > self.width() - 8:
            return -1
        i = self.top + int((pos.y() - y0) // ROW_H)
        return i if self.top <= i < min(len(self.results), self.top + MAX_ROWS) else -1

    def _clear_rect(self) -> QRectF:
        return QRectF(self.width() - 50, BAR_H / 2 - 14, 28, 28)

    def mouseMoveEvent(self, e):
        pos = e.position()
        row = self._row_at(pos)
        chip = next((g for r, g in self._chip_rects if r.contains(pos)), None)
        clear = bool(self.edit.text()) and self._clear_rect().contains(pos)
        if row != self.hover or chip != self._hover_chip or clear != self._clear_hover:
            self.hover, self._hover_chip, self._clear_hover = row, chip, clear
            self._kick()
        self.setCursor(Qt.CursorShape.PointingHandCursor if (row >= 0 or chip is not None or clear)
                       else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, e):
        self.hover, self._hover_chip, self._clear_hover = -1, None, False
        self._kick()

    def mousePressEvent(self, e):
        pos = e.position()
        if self.edit.text() and self._clear_rect().contains(pos):
            self.edit.clear()
            self.edit.setFocus()
            return
        for r, gid in self._chip_rects:
            if r.contains(pos):
                self.set_filter(gid)
                return
        i = self._row_at(pos)
        if i < 0:
            self.edit.setFocus()
            return
        self.sel = i
        self._reveal_sel(flash=False)
        self._kick()
        if e.button() == Qt.MouseButton.RightButton:
            self._row_menu(i, e.globalPosition().toPoint())
        elif e.button() == Qt.MouseButton.LeftButton:
            ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.activate(i, "folder" if ctrl else "open")

    def wheelEvent(self, e):
        if len(self.results) <= MAX_ROWS:
            return
        step = -1 if e.angleDelta().y() > 0 else 1
        self.top = max(0, min(len(self.results) - MAX_ROWS, self.top + step))
        self.hover = self._row_at(e.position())
        self._kick()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.edit.setGeometry(QRect(56, 14, self.width() - 56 - 150, BAR_H - 28))

    # ── animation ────────────────────────────────────────────────────────────

    def _kick(self):
        self._last_t = time.monotonic()
        if not self._anim.isActive():
            self._anim.start(16)
        self.update()

    def _tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last_t)
        self._last_t = now
        busy = False
        if self._open_at:
            t = min(1.0, (now - self._open_at) / 0.2)
            self.setWindowOpacity(ds._ease_out(t))
            if t >= 1.0:
                self._open_at = 0.0
            busy = True
        target = self._row_y(self.sel)
        if self._sel_y < 0:
            self._sel_y = target
        elif abs(self._sel_y - target) > 0.3:
            self._sel_y += (target - self._sel_y) * min(1.0, dt * 20.0)
            busy = True
        else:
            self._sel_y = target
        gid = self.results[self.sel][1] if 0 <= self.sel < len(self.results) else self.filter
        want = self.accent_of(gid)
        if self._acc != want:
            k = min(1.0, dt * 9.0)
            mixed = ds._mix(self._acc, want, k)
            if abs(mixed.red() - want.red()) + abs(mixed.green() - want.green()) + abs(mixed.blue() - want.blue()) < 6:
                mixed = QColor(want)
            self._acc = mixed
            busy = True
        if now - self._rows_at < 0.45:
            busy = True
        self.update()
        if not busy:
            self._anim.stop()

    # ── painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        acc = self._acc
        now = time.monotonic()
        radius = 8.0 if self._glass else 18.0
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        top, bottom, gs = ds.theme_body(self.mgr.theme, self._glass, (150, 190), (238, 248))
        body = QLinearGradient(0, 0, 0, h)
        body.setColorAt(0.0, top)
        body.setColorAt(1.0, bottom)
        p.fillPath(shape, body)
        glow = QRadialGradient(QPointF(40, 8), max(200.0, w * 0.7))
        glow.setColorAt(0.0, ds._alpha(acc, int(95 * gs)))
        glow.setColorAt(0.5, ds._alpha(acc, int(18 * gs)))
        glow.setColorAt(1.0, ds._alpha(acc, 0))
        p.fillPath(shape, glow)
        edge = QLinearGradient(0, 0, 0, h)
        edge.setColorAt(0.0, QColor(255, 255, 255, 110))
        edge.setColorAt(0.25, QColor(255, 255, 255, 34))
        edge.setColorAt(1.0, QColor(255, 255, 255, 20))
        p.setPen(QPen(edge, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)

        self._paint_bar(p, w, acc)
        y = BAR_H
        chips = self.chip_groups()
        self._chip_rects = []
        if chips:
            self._paint_chips(p, w, y, chips)
            y += CHIPS_H
        if self.mode == "empty":
            self._paint_empty(p, w, y, acc)
        elif self.results:
            self._paint_rows(p, w, y, acc, now)
        self._paint_footer(p, w, h, acc)

    def _paint_bar(self, p: QPainter, w: int, acc: QColor):
        # search glyph in a soft accent disc
        c = QPointF(30, BAR_H / 2)
        disc = QRadialGradient(c, 20)
        disc.setColorAt(0.0, ds._alpha(acc, 90))
        disc.setColorAt(1.0, ds._alpha(acc, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(disc)
        p.drawEllipse(c, 20, 20)
        p.setFont(ds._glyph_font(14))
        p.setPen(ds._mix(acc, QColor(255, 255, 255), 0.55))
        p.drawText(QRectF(c.x() - 14, c.y() - 14, 28, 28), Qt.AlignmentFlag.AlignCenter, "")
        right = w - 22.0
        if self.edit.text():
            r = self._clear_rect()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 46 if self._clear_hover else 20))
            p.drawEllipse(r.center(), 13, 13)
            p.setFont(ds._glyph_font(8))
            p.setPen(QColor(255, 255, 255, 230 if self._clear_hover else 160))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "")
            right = r.left() - 10
            if self.mode != "recent":
                n = len(self._all)
                label = "No results" if not n else f"{n}{'+' if n >= 60 else ''} result{'s' if n != 1 else ''}"
                p.setFont(ds._font(8.5, QFont.Weight.DemiBold))
                p.setPen(QColor(255, 255, 255, 120))
                p.drawText(QRectF(right - 110, 0, 110, BAR_H),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, label)
        elif self.mgr.hotkey:
            self._keycap(p, right, BAR_H / 2, self.mgr.hotkey, align_right=True)
        line = QLinearGradient(16, 0, w - 16, 0)
        line.setColorAt(0.0, ds._alpha(acc, 170))
        line.setColorAt(0.5, QColor(255, 255, 255, 30))
        line.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(QPen(line, 1.0))
        p.drawLine(QPointF(16, BAR_H - 0.5), QPointF(w - 16, BAR_H - 0.5))

    def _paint_chips(self, p: QPainter, w: int, y: int, chips: List[Tuple[str, int]]):
        font = ds._font(8.5, QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        p.setFont(font)
        x = 16.0
        entries = [("", "All", len(self._all))] + [(g, self.mgr.group(g).get("title", g), n) for g, n in chips]
        for gid, title, n in entries:
            text = f"{title}  {n}"
            cw = fm.horizontalAdvance(text) + (34 if gid else 22)
            if x + cw > w - 16:
                break
            r = QRectF(x, y + 8, cw, 26)
            self._chip_rects.append((r, gid))
            a = self.accent_of(gid)
            on, hov = self.filter == gid, self._hover_chip == gid
            if on:
                g = QLinearGradient(r.topLeft(), r.bottomLeft())
                g.setColorAt(0.0, ds._alpha(a, 175))
                g.setColorAt(1.0, ds._alpha(a, 120))
                p.setBrush(g)
                p.setPen(QPen(ds._mix(a, QColor(255, 255, 255), 0.45, 220), 1.0))
            else:
                p.setBrush(QColor(255, 255, 255, 30 if hov else 14))
                p.setPen(QPen(QColor(255, 255, 255, 46 if hov else 26), 1.0))
            p.drawRoundedRect(r, 13, 13)
            tx = r.left() + 11
            if gid:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255) if on else a)
                p.drawEllipse(QPointF(tx + 4, r.center().y()), 4, 4)
                tx += 13
            p.setPen(QColor(255, 255, 255, 250 if on else 200))
            p.drawText(QRectF(tx, r.top(), r.right() - tx, r.height()), Qt.AlignmentFlag.AlignVCenter, text)
            x += cw + 8

    def _paint_rows(self, p: QPainter, w: int, y: int, acc: QColor, now: float):
        # list heading
        p.setFont(ds._font(7.5, QFont.Weight.Bold))
        head = "RECENTLY CHANGED" if self.mode == "recent" else "BEST MATCHES"
        if self.filter:
            head = self.mgr.group(self.filter).get("title", "").upper()
        f = p.font()
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 110))
        p.drawText(QRectF(22, y + 6, w - 44, LIST_HEAD - 6), Qt.AlignmentFlag.AlignVCenter, head)
        if len(self.results) > MAX_ROWS:
            more = f"{self.top + 1}–{min(len(self.results), self.top + MAX_ROWS)} of {len(self.results)}"
            p.drawText(QRectF(22, y + 6, w - 44, LIST_HEAD - 6),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, more)

        clip_top = y + LIST_HEAD
        p.save()
        p.setClipRect(QRectF(0, clip_top, w, self._visible_rows() * ROW_H + 4))
        # the selection card slides between rows
        if 0 <= self.sel < len(self.results):
            sa = self.accent_of(self.results[self.sel][1])
            card = QRectF(10, self._sel_y + 2, w - 20, ROW_H - 4)
            g = QLinearGradient(card.topLeft(), card.topRight())
            g.setColorAt(0.0, ds._alpha(sa, 120))
            g.setColorAt(1.0, ds._alpha(sa, 38))
            p.setBrush(g)
            p.setPen(QPen(ds._mix(sa, QColor(255, 255, 255), 0.4, 150), 1.0))
            p.drawRoundedRect(card, 12, 12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ds._mix(sa, QColor(255, 255, 255), 0.25))
            p.drawRoundedRect(QRectF(card.left() + 4, card.top() + 12, 3, card.height() - 24), 1.5, 1.5)

        tokens = self.edit.text().lower().split()
        dpr = self.devicePixelRatioF()
        title_font = ds._font(10, QFont.Weight.DemiBold)
        sub_font = ds._font(8.5)
        chip_font = ds._font(8, QFont.Weight.DemiBold)
        tfm, cfm = QFontMetrics(title_font), QFontMetrics(chip_font)
        for i in range(self.top, min(len(self.results), self.top + MAX_ROWS)):
            it, gid, _s = self.results[i]
            row = QRectF(10, self._row_y(i) + 2, w - 20, ROW_H - 4)
            t = ds._ease_out((now - self._rows_at - (i - self.top) * 0.03) / 0.22)
            if t <= 0:
                continue
            p.save()
            p.setOpacity(t)
            p.translate((1 - t) * 14, 0)
            a = self.accent_of(gid)
            selected = i == self.sel
            if i == self.hover and not selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 18))
                p.drawRoundedRect(row, 12, 12)
            # icon
            ic = QRectF(row.left() + 16, row.center().y() - ICON / 2, ICON, ICON)
            pm = self.mgr.icon_for(it, int(ICON * dpr * 1.25))
            if pm is not None and not pm.isNull():
                s = pm.size() / dpr
                fit = min(ICON / max(1.0, s.width()), ICON / max(1.0, s.height()))
                iw, ih = s.width() * fit, s.height() * fit
                target = QRectF(ic.center().x() - iw / 2, ic.center().y() - ih / 2, iw, ih)
                if it.kind == "image" and self.mgr.has_thumb(it):
                    frame = QPainterPath()
                    frame.addRoundedRect(target, 5, 5)
                    p.save()
                    p.setClipPath(frame, Qt.ClipOperation.IntersectClip)
                    p.drawPixmap(target, pm, QRectF(pm.rect()))
                    p.restore()
                    p.setPen(QPen(QColor(255, 255, 255, 190), 1.0))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(frame)
                else:
                    p.drawPixmap(target, pm, QRectF(pm.rect()))
            # section chip on the right
            title = self.mgr.group(gid).get("title", "")
            cw = cfm.horizontalAdvance(title) + 34
            chip = QRectF(row.right() - 14 - cw, row.center().y() - 11, cw, 22)
            p.setPen(QPen(ds._alpha(a, 150 if selected else 100), 1.0))
            p.setBrush(ds._alpha(a, 70 if selected else 40))
            p.drawRoundedRect(chip, 11, 11)
            p.setFont(ds._glyph_font(8))
            p.setPen(ds._mix(a, QColor(255, 255, 255), 0.6))
            p.drawText(QRectF(chip.left() + 6, chip.top(), 16, chip.height()), Qt.AlignmentFlag.AlignCenter,
                       ds.section_glyph(self.mgr.group(gid)))
            p.setFont(chip_font)
            p.drawText(QRectF(chip.left() + 24, chip.top(), cw - 28, chip.height()),
                       Qt.AlignmentFlag.AlignVCenter, title)
            # name, with the matching letters lit up
            tx = ic.right() + 14
            room = chip.left() - 12 - tx
            label = it.label
            shown = tfm.elidedText(label, Qt.TextElideMode.ElideRight, int(room))
            ty = row.top() + 9
            if tokens:
                cut = len(shown) - (1 if shown != label else 0)
                for s0, s1 in ds.match_ranges(label, tokens):
                    if s0 >= cut:
                        continue
                    s1 = min(s1, cut)
                    x0 = tx + tfm.horizontalAdvance(shown[:s0])
                    x1 = tx + tfm.horizontalAdvance(shown[:s1])
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(ds._alpha(a, 150))
                    p.drawRoundedRect(QRectF(x0 - 2, ty + 2.5, x1 - x0 + 4, tfm.height() - 1), 4, 4)
            p.setFont(title_font)
            p.setPen(QColor(255, 255, 255, 250 if selected else 230))
            p.drawText(QRectF(tx, ty, room + 4, tfm.height() + 2), Qt.AlignmentFlag.AlignVCenter, shown)
            p.setFont(sub_font)
            p.setPen(QColor(255, 255, 255, 150 if selected else 120))
            sub = QFontMetrics(sub_font).elidedText(describe(it), Qt.TextElideMode.ElideRight, int(room))
            p.drawText(QRectF(tx, ty + tfm.height() + 3, room, 18), Qt.AlignmentFlag.AlignVCenter, sub)
            p.restore()
        p.restore()

    def _paint_empty(self, p: QPainter, w: int, y: int, acc: QColor):
        c = QPointF(w / 2, y + 40)
        halo = QRadialGradient(c, 34)
        halo.setColorAt(0.0, ds._alpha(acc, 80))
        halo.setColorAt(1.0, ds._alpha(acc, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(c, 34, 34)
        p.setFont(ds._glyph_font(20))
        p.setPen(QColor(255, 255, 255, 170))
        p.drawText(QRectF(c.x() - 20, c.y() - 20, 40, 40), Qt.AlignmentFlag.AlignCenter, "")
        p.setFont(ds._font(11, QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255, 235))
        q = QFontMetrics(p.font()).elidedText(self.edit.text().strip(), Qt.TextElideMode.ElideRight, w - 200)
        p.drawText(QRectF(0, y + 70, w, 24), Qt.AlignmentFlag.AlignCenter, f"Nothing on your desktop matches “{q}”")
        p.setFont(ds._font(8.5))
        p.setPen(QColor(255, 255, 255, 130))
        p.drawText(QRectF(0, y + 94, w, 20), Qt.AlignmentFlag.AlignCenter,
                   "Try part of the name, or a type such as pdf, png or zip")

    def _paint_footer(self, p: QPainter, w: int, h: int, acc: QColor):
        y = h - FOOT_H
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(16, y + 0.5), QPointF(w - 16, y + 0.5))
        cy = y + FOOT_H / 2
        x = 18.0
        hints = [("↑↓", "Select"), ("Enter", "Open"), ("Ctrl+Enter", "Show in folder"), ("Esc", "Close")]
        if self.chip_groups():
            hints.insert(3, ("Tab", "Section"))
        p.setFont(ds._font(8))
        fm = QFontMetrics(ds._font(8))
        for key, what in hints:
            if x + fm.horizontalAdvance(key + what) + 40 > w - 16:
                break
            x = self._keycap(p, x, cy, key) + 6
            p.setFont(ds._font(8))
            p.setPen(QColor(255, 255, 255, 135))
            p.drawText(QRectF(x, y, fm.horizontalAdvance(what) + 4, FOOT_H), Qt.AlignmentFlag.AlignVCenter, what)
            x += fm.horizontalAdvance(what) + 16
        # a small brand mark on the right, when there is room for it
        brand_font = ds._font(7.5, QFont.Weight.DemiBold)
        if x + QFontMetrics(brand_font).horizontalAdvance("Desktop Sections") + 8 < w - 18:
            p.setFont(brand_font)
            p.setPen(ds._mix(acc, QColor(255, 255, 255), 0.5, 150))
            p.drawText(QRectF(0, y, w - 18, FOOT_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       "Desktop Sections")

    def _keycap(self, p: QPainter, x: float, cy: float, text: str, align_right: bool = False) -> float:
        font = ds._font(7.5, QFont.Weight.Bold)
        fm = QFontMetrics(font)
        kw = fm.horizontalAdvance(text) + 12
        if align_right:
            x -= kw
        r = QRectF(x, cy - 10, kw, 20)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0.0, QColor(255, 255, 255, 34))
        g.setColorAt(1.0, QColor(255, 255, 255, 16))
        p.setBrush(g)
        p.setPen(QPen(QColor(255, 255, 255, 50), 1.0))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QPen(QColor(0, 0, 0, 60), 1.0))
        p.drawLine(QPointF(r.left() + 4, r.bottom() + 0.5), QPointF(r.right() - 4, r.bottom() + 0.5))
        p.setFont(font)
        p.setPen(QColor(255, 255, 255, 215))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        return r.right()


# ── global hotkey ────────────────────────────────────────────────────────────

HOTKEY_ID = 0x5C1F
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
VK_F = 0x46
WM_HOTKEY = 0x0312
# First free one wins
HOTKEYS = ((MOD_WIN | MOD_ALT, "Win+Alt+F"), (MOD_CONTROL | MOD_ALT | MOD_SHIFT, "Ctrl+Alt+Shift+F"))


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                QTimer.singleShot(0, self._callback)
                return True, 0
        return False, 0


_filter: Optional[_HotkeyFilter] = None


def register_hotkey(callback) -> str:
    """Listen for the search hotkey; returns its name, or "" if none was free."""
    global _filter
    if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return ""
    app = QApplication.instance()
    if app is None:
        return ""
    user32 = ctypes.windll.user32
    for mods, label in HOTKEYS:
        if user32.RegisterHotKey(None, HOTKEY_ID, mods | MOD_NOREPEAT, VK_F):
            if _filter is None:
                _filter = _HotkeyFilter(lambda: callback(""))
                app.installNativeEventFilter(_filter)
            print(f"[desktop_search] search on {label}")
            return label
    return ""


def unregister_hotkey():
    global _filter
    if sys.platform != "win32":
        return
    ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
    app = QApplication.instance()
    if _filter is not None and app is not None:
        app.removeNativeEventFilter(_filter)
    _filter = None
