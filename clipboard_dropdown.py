"""
Quick clipboard history that drops down from the Origin Island.

Press Win+Alt+V anywhere (or use the tray / pet menu, or "ALL ▾" on the
Island's clipboard tab) and a panel slides down from under the Island with the
last 30 things you copied:

  • type to search
  • Enter or click: paste it into the app you were using
  • Ctrl+Enter or right-click: just copy it
  • Delete: forget that item · Esc or click away: close

Only text is kept, only in memory (never written to disk), and anything that
looks like a password or token is skipped (island_productivity.looks_like_password).
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes as wt
from typing import List, Optional

from PySide6.QtCore import (QAbstractNativeEventFilter, QEasingCurve, QObject, QPoint,
                            QPropertyAnimation, QRectF, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

MAX_ITEMS = 30
HOTKEY_ID = 0x5C1B
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
VK_V = 0x56
# First free one wins: Win+Alt+V, else Ctrl+Alt+Shift+V
HOTKEYS = ((MOD_WIN | MOD_ALT, "Win+Alt+V"), (MOD_CONTROL | MOD_ALT | MOD_SHIFT, "Ctrl+Alt+Shift+V"))
WM_HOTKEY = 0x0312
PANEL_W = 400


def _looks_secret(text: str) -> bool:
    try:
        from island_productivity import looks_like_password
        return looks_like_password(text)
    except Exception:
        return False


class ClipStore(QObject):
    """The history itself: newest first, no duplicates."""
    changed = Signal()

    def __init__(self, clipboard=None, parent=None):
        super().__init__(parent)
        self.items: List[dict] = []
        self._clipboard = clipboard
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard)
            self.add(clipboard.text())

    def _on_clipboard(self):
        try:
            self.add(self._clipboard.text())
        except RuntimeError:
            pass

    def add(self, text: str) -> bool:
        if not text or not text.strip() or len(text) > 100_000 or _looks_secret(text):
            return False
        self.items = [i for i in self.items if i["text"] != text]
        self.items.insert(0, {"text": text, "time": time.time()})
        del self.items[MAX_ITEMS:]
        self.changed.emit()
        return True

    def remove(self, text: str):
        self.items = [i for i in self.items if i["text"] != text]
        self.changed.emit()

    def clear(self):
        self.items = []
        self.changed.emit()

    def search(self, query: str) -> List[dict]:
        q = query.strip().lower()
        if not q:
            return list(self.items)
        words = q.split()
        return [i for i in self.items if all(w in i["text"].lower() for w in words)]


def _ago(ts: float) -> str:
    s = max(0, int(time.time() - ts))
    if s < 60:
        return "now"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


class _List(QListWidget):
    """Right-click = copy only."""
    copy_only = Signal(QListWidgetItem)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            item = self.itemAt(e.position().toPoint())
            if item is not None:
                self.copy_only.emit(item)
            return
        super().mousePressEvent(e)


class ClipboardDropdown(QWidget):
    def __init__(self, store: ClipStore, hotkey_label: str = ""):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Clipboard History")
        self.store = store
        self.hotkey_label = hotkey_label
        self._prev_hwnd = 0
        self._shown_at = 0.0

        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search what you copied…")
        self.search.textChanged.connect(self._refill)
        self.search.installEventFilter(self)

        self.list = _List(self)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.itemClicked.connect(lambda it: self._choose(it, paste=True))
        self.list.copy_only.connect(lambda it: self._choose(it, paste=False))
        self.list.installEventFilter(self)

        self.hint = QLabel(self)
        self.clear_btn = QPushButton("Clear all", self)
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(self._clear)

        title = QLabel("📋  Clipboard History", self)
        title.setObjectName("title")
        top = QHBoxLayout()
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.clear_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.hint)

        self.setStyleSheet("""
            QLabel { color: rgba(255,255,255,150); font: 8pt 'Segoe UI'; }
            QLabel#title { color: white; font: bold 10pt 'Segoe UI'; }
            QLineEdit { background: rgba(255,255,255,18); color: white; border: 1px solid rgba(255,255,255,30);
                        border-radius: 10px; padding: 6px 10px; font: 9pt 'Segoe UI';
                        selection-background-color: rgba(120,140,255,160); }
            QLineEdit:focus { border: 1px solid rgba(140,160,255,170); }
            QListWidget { background: transparent; border: none; color: white; font: 9pt 'Segoe UI';
                          outline: none; }
            QListWidget::item { background: rgba(255,255,255,10); border-radius: 9px; padding: 7px 9px;
                                margin: 2px 0; }
            QListWidget::item:hover { background: rgba(255,255,255,26); }
            QListWidget::item:selected { background: rgba(120,140,255,80); color: white; }
            QPushButton { background: rgba(255,255,255,16); color: rgba(255,255,255,200); border: none;
                          border-radius: 8px; padding: 3px 10px; font: 8pt 'Segoe UI'; }
            QPushButton:hover { background: rgba(255,90,90,90); color: white; }
            QScrollBar:vertical { background: transparent; width: 6px; }
            QScrollBar::handle:vertical { background: rgba(255,255,255,50); border-radius: 3px; min-height: 24px; }
            QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
        """)
        self._anim_pos = QPropertyAnimation(self, b"pos", self)
        self._anim_pos.setDuration(170)
        self._anim_pos.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim_fade.setDuration(150)
        store.changed.connect(lambda: self.isVisible() and self._refill())

    # ── content ──────────────────────────────────────────────────────────────

    def _refill(self):
        cur = self.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.list.currentItem() else None
        self.list.clear()
        found = self.store.search(self.search.text())
        for it in found:
            one_line = " ".join(it["text"].split())
            if len(one_line) > 160:
                one_line = one_line[:160] + "…"
            lines = it["text"].count("\n") + 1
            extra = f"  ·  {lines} lines" if lines > 1 else ""
            item = QListWidgetItem(f"{one_line}\n{_ago(it['time'])}{extra}")
            item.setData(Qt.ItemDataRole.UserRole, it["text"])
            item.setToolTip(it["text"][:600])
            self.list.addItem(item)
            if it["text"] == cur:
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        if not self.store.items:
            self.hint.setText("Nothing yet: copy some text and it shows up here.")
        elif not found:
            self.hint.setText("No match.")
        else:
            first = "paste" if self._prev_hwnd else "copy"
            self.hint.setText(f"Enter / click: {first}  ·  Ctrl+Enter / right-click: copy  ·  Del: forget")
        self.clear_btn.setVisible(bool(self.store.items))
        rows = max(1, min(7, self.list.count()))
        self.resize(PANEL_W, 128 + rows * 52)

    def _choose(self, item: Optional[QListWidgetItem], paste: bool):
        if item is None:
            return
        text = item.data(Qt.ItemDataRole.UserRole)
        QGuiApplication.clipboard().setText(text)
        target = self._prev_hwnd
        self.hide()
        if paste and target and sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.SetForegroundWindow(target)
            QTimer.singleShot(90, _send_ctrl_v)

    def _clear(self):
        self.store.clear()
        self.search.clear()

    # ── keys ─────────────────────────────────────────────────────────────────

    def eventFilter(self, obj, e):
        if e.type() == e.Type.KeyPress:
            k = e.key()
            if k == Qt.Key.Key_Escape:
                self.hide()
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self._choose(self.list.currentItem(), paste=not ctrl)
                return True
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp) \
                    and obj is self.search:
                row = self.list.currentRow() + (1 if k in (Qt.Key.Key_Down, Qt.Key.Key_PageDown) else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
            if k == Qt.Key.Key_Delete and (obj is self.list or not self.search.text()):
                item = self.list.currentItem()
                if item is not None:
                    self.store.remove(item.data(Qt.ItemDataRole.UserRole))
                return True
        return super().eventFilter(obj, e)

    def changeEvent(self, e):
        # Click anywhere else: close (but not in the first moment, while we take focus)
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow() \
                and time.monotonic() - self._shown_at > 0.3:
            self.hide()
        super().changeEvent(e)

    # ── look ─────────────────────────────────────────────────────────────────

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.fillPath(path, QColor(14, 16, 24))
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.drawPath(path)

    # ── show / hide ──────────────────────────────────────────────────────────

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.open()

    def open(self):
        self._prev_hwnd = _paste_target()
        self.search.clear()
        self._refill()
        self.list.setCurrentRow(0)
        end = self._anchor()
        self._shown_at = time.monotonic()
        self.setWindowOpacity(0.0)
        self.move(end - QPoint(0, 16))
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()
        self._anim_pos.stop()
        self._anim_pos.setStartValue(end - QPoint(0, 16))
        self._anim_pos.setEndValue(end)
        self._anim_pos.start()
        self._anim_fade.stop()
        self._anim_fade.setStartValue(0.0)
        self._anim_fade.setEndValue(1.0)
        self._anim_fade.start()

    def _anchor(self) -> QPoint:
        """Just under the Island when it is showing, else top-centre of the screen with the cursor."""
        isl = _visible_island()
        if isl is not None:
            g = isl.frameGeometry()
            return QPoint(g.center().x() - self.width() // 2, g.bottom() + 8)
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = screen.availableGeometry()
        return QPoint(a.center().x() - self.width() // 2, a.top() + 14)


def _visible_island():
    try:
        import game_mode
        gm = game_mode.manager()
        islands = gm._all_islands() if gm is not None else []
    except Exception:
        islands = []
    for isl in islands:
        try:
            if isl.isVisible() and not getattr(isl, "_is_retracted", False):
                return isl
        except RuntimeError:
            pass
    return None


def _paste_target() -> int:
    """The window to paste into: the app in front, unless that is the taskbar or PixelPet itself."""
    if sys.platform != "win32":
        return 0
    import os
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wt.HWND
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    if pid.value == os.getpid() or buf.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                                                 "NotifyIconOverflowWindow", "Progman", "WorkerW"):
        return 0
    return int(hwnd)


def _send_ctrl_v():
    user32 = ctypes.windll.user32
    for vk, up in ((0x11, 0), (VK_V, 0), (VK_V, 2), (0x11, 2)):   # Ctrl down, V down, V up, Ctrl up
        user32.keybd_event(vk, 0, up, 0)


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG" or event_type == "windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                QTimer.singleShot(0, self._callback)
                return True, 0
        return False, 0


_store: Optional[ClipStore] = None
_panel: Optional[ClipboardDropdown] = None
_filter: Optional[_HotkeyFilter] = None
_hotkey_label = ""


def _register_hotkey() -> str:
    if sys.platform != "win32":
        return ""
    user32 = ctypes.windll.user32
    for mods, label in HOTKEYS:
        if user32.RegisterHotKey(None, HOTKEY_ID, mods | MOD_NOREPEAT, VK_V):
            return label
    return ""


def _unregister_hotkey():
    if sys.platform == "win32" and _hotkey_label:
        ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)


def install() -> Optional[ClipboardDropdown]:
    """Start keeping history and listen for the hotkey. Safe to call twice."""
    global _store, _panel, _filter, _hotkey_label
    if _panel is not None:
        return _panel
    app = QApplication.instance()
    _store = ClipStore(QGuiApplication.clipboard(), parent=app)
    _hotkey_label = _register_hotkey()
    _panel = ClipboardDropdown(_store, _hotkey_label)
    if _hotkey_label:
        _filter = _HotkeyFilter(_panel.toggle)
        app.installNativeEventFilter(_filter)
        app.aboutToQuit.connect(_unregister_hotkey)
        print(f"[clipboard] history on {_hotkey_label}")
    return _panel


def panel() -> Optional[ClipboardDropdown]:
    return _panel


def hotkey_label() -> str:
    return _hotkey_label


def open_history():
    p = install()
    if p is not None:
        p.open()
