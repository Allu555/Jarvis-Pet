"""
Desktop Sections: your desktop files sorted into tidy boxes, like an Android home screen.

Every file and shortcut on the desktop goes into a section by type: Apps,
Folders, Documents, Pictures, Videos, Music, Archives and Other. Drag a file
into another section and it stays there (remembered by path). You can also
make your own sections, rename them, and delete them.

A section is a glass box sitting on the desktop:
  • drag its title to move it, drag the bottom-right corner to resize it
  • double-click the title to roll it up to just the title (and back)
  • scroll inside it when it holds more than fits
  • double-click a file to open it, drag it out to Explorer, an app or the
    Recycle Bin, or drop files from Explorer onto a section to put them on
    the desktop in that section
  • right-click a file: Open, Open file location, Move to, Rename (F2),
    Delete, Properties. Right-click the title: rename, sort, roll up, new
    section, new folder, arrange…

While Desktop Sections is on, Windows' own desktop icons are hidden (the files
stay exactly where they are). Turning it off, or quitting PixelPet, shows them
again. Settings live in %APPDATA%\\PixelPet\\desktop_sections.json.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import (QFileInfo, QFileSystemWatcher, QMimeData, QObject, QPoint, QPointF,
                            QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QDrag, QFont, QFontMetrics, QGuiApplication,
                           QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QFileIconProvider, QLineEdit, QMenu, QWidget

CONFIG_PATH = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "desktop_sections.json"
MIME_ITEMS = "application/x-pixelpet-desktop-items"

# ── sorting files into kinds ─────────────────────────────────────────────────

_EXT_KINDS = {
    "app": ".lnk .url .exe .appref-ms .msc .website .bat .cmd .msi",
    "document": (".pdf .doc .docx .odt .rtf .txt .md .xls .xlsx .xlsm .csv .ods .ppt .pptx .odp "
                 ".epub .pages .numbers .key .one .log .xps .oxps"),
    "code": (".py .ipynb .js .ts .tsx .jsx .html .htm .css .json .xml .yaml .yml .java .c .cpp .h "
             ".cs .go .rs .php .rb .sh .ps1 .sql .kt .swift .lua .ini .toml"),
    "image": ".png .jpg .jpeg .gif .bmp .webp .heic .heif .svg .ico .tif .tiff .raw .psd .avif .jfif",
    "video": ".mp4 .mkv .avi .mov .webm .wmv .m4v .flv .mpg .mpeg .3gp",
    "audio": ".mp3 .wav .flac .m4a .aac .ogg .wma .opus .mid .midi",
    "archive": ".zip .rar .7z .tar .gz .bz2 .xz .iso .cab .tgz",
}
EXT_KIND = {ext: kind for kind, exts in _EXT_KINDS.items() for ext in exts.split()}

DEFAULT_GROUPS = [
    {"id": "apps", "title": "Apps", "kinds": ["system", "app"]},
    {"id": "folders", "title": "Folders", "kinds": ["folder"]},
    {"id": "documents", "title": "Documents", "kinds": ["document", "code"]},
    {"id": "images", "title": "Pictures", "kinds": ["image"]},
    {"id": "videos", "title": "Videos", "kinds": ["video"]},
    {"id": "music", "title": "Music", "kinds": ["audio"]},
    {"id": "archives", "title": "Archives", "kinds": ["archive"]},
    {"id": "other", "title": "Other", "kinds": ["other"]},
]
SORTS = (("name", "Name"), ("type", "Type"), ("date", "Date Modified"), ("size", "Size"),
         ("manual", "My Order"))
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}

# geometry (logical px)
CELL_W, CELL_H = 84, 86
ICON = 40
TITLE_H = 32
PAD = 10
GRIP = 14
DEFAULT_COLS = 4
DEFAULT_ROWS = 3
GAP = 14


def classify(path: str, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    return EXT_KIND.get(os.path.splitext(path)[1].lower(), "other")


@dataclass
class DeskItem:
    path: str
    name: str            # file name
    label: str           # what to show (no .lnk / .url; hidden extensions follow Explorer)
    kind: str
    is_dir: bool
    mtime: float
    size: int

    @property
    def key(self) -> str:
        if self.kind == "system":
            return self.path.lower()
        return os.path.normcase(os.path.normpath(self.path))

    @property
    def is_recycle_bin(self) -> bool:
        return self.kind == "system" and RECYCLE_BIN.lower() in self.path.lower()


def _hide_known_extensions() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return bool(winreg.QueryValueEx(k, "HideFileExt")[0])
    except OSError:
        return True


def display_label(name: str, is_dir: bool, hide_ext: bool) -> str:
    if is_dir:
        return name
    stem, ext = os.path.splitext(name)
    if ext.lower() in (".lnk", ".url", ".appref-ms", ".website") or (hide_ext and ext and stem):
        return stem
    return name


def scan(folders: List[str], hide_ext: Optional[bool] = None) -> List[DeskItem]:
    """Every visible file and folder in the given desktop folders."""
    if hide_ext is None:
        hide_ext = _hide_known_extensions()
    items: List[DeskItem] = []
    seen = set()
    for folder in folders:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.lower() in SKIP_NAMES or e.name.startswith("~$"):
                continue
            try:
                st = e.stat()
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & 0x2 or attrs & 0x4:          # hidden / system
                    continue
                is_dir = e.is_dir()
            except OSError:
                continue
            item = DeskItem(path=e.path, name=e.name, label=display_label(e.name, is_dir, hide_ext),
                            kind=classify(e.name, is_dir), is_dir=is_dir, mtime=st.st_mtime,
                            size=0 if is_dir else st.st_size)
            if item.key not in seen:
                seen.add(item.key)
                items.append(item)
    return items


RECYCLE_BIN = "{645FF040-5081-101B-9F08-00AA002F954E}"
THIS_PC = "{20D04FE0-3AEA-1069-A2D8-08002B30309D}"
SYSTEM_ITEMS = ((RECYCLE_BIN, "Recycle Bin"), (THIS_PC, "This PC"))


def system_items() -> List[DeskItem]:
    """Recycle Bin / This PC, when Windows' desktop icon settings show them."""
    out = []
    shown = {RECYCLE_BIN: True, THIS_PC: False}
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion"
                                r"\Explorer\HideDesktopIcons\NewStartPanel") as k:
                for guid in shown:
                    try:
                        shown[guid] = winreg.QueryValueEx(k, guid)[0] == 0
                    except OSError:
                        pass
        except OSError:
            pass
    for guid, label in SYSTEM_ITEMS:
        if shown.get(guid):
            out.append(DeskItem(path=f"shell:::{guid}", name=label, label=label, kind="system",
                                is_dir=False, mtime=0.0, size=0))
    return out


def assign(items: List[DeskItem], groups: List[dict], overrides: Dict[str, str]) -> Dict[str, List[DeskItem]]:
    """Which section each item goes into: your own choice first, then by kind, else Other."""
    ids = [g["id"] for g in groups]
    by_kind: Dict[str, str] = {}
    for g in groups:
        for k in g.get("kinds", []):
            by_kind.setdefault(k, g["id"])
    fallback = by_kind.get("other") or (ids[-1] if ids else "")
    out: Dict[str, List[DeskItem]] = {gid: [] for gid in ids}
    for it in items:
        gid = overrides.get(it.key)
        if gid not in out:
            gid = by_kind.get(it.kind, fallback)
        if gid in out:
            out[gid].append(it)
    return out


def sort_items(items: List[DeskItem], mode: str, order: List[str]) -> List[DeskItem]:
    by_name = sorted(items, key=lambda i: (i.kind != "system", not i.is_dir, i.label.lower()))
    if mode == "type":
        return sorted(by_name, key=lambda i: (i.kind, os.path.splitext(i.name)[1].lower()))
    if mode == "date":
        return sorted(items, key=lambda i: -i.mtime)
    if mode == "size":
        return sorted(items, key=lambda i: -i.size)
    if mode == "manual":
        rank = {k: n for n, k in enumerate(order)}
        return sorted(by_name, key=lambda i: rank.get(i.key, len(rank)))
    return by_name


def section_size(count: int, cols: int = DEFAULT_COLS, max_rows: int = DEFAULT_ROWS) -> Tuple[int, int]:
    rows = max(1, min(max_rows, math.ceil(max(1, count) / cols)))
    return PAD * 2 + cols * CELL_W, TITLE_H + PAD + rows * CELL_H + PAD // 2


def auto_layout(sizes: List[Tuple[str, int, int]], area: QRect) -> Dict[str, QRect]:
    """Stack sections down columns from the top-left of the screen, wrapping to the next column."""
    out: Dict[str, QRect] = {}
    x, y, col_w = area.left() + 20, area.top() + 20, 0
    for gid, w, h in sizes:
        if y + h > area.bottom() - 20 and y > area.top() + 20:
            x += col_w + GAP
            y, col_w = area.top() + 20, 0
        out[gid] = QRect(x, y, w, h)
        y += h + GAP
        col_w = max(col_w, w)
    return out


# ── Win32 bits ───────────────────────────────────────────────────────────────

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _shell32 = ctypes.windll.shell32
    _user32.FindWindowW.restype = wt.HWND
    _user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    _user32.FindWindowExW.restype = wt.HWND
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.IsWindowVisible.argtypes = [wt.HWND]
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
    _user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
else:
    _user32 = _shell32 = None


def desktop_folders() -> List[str]:
    """The user's desktop (wherever it lives, e.g. OneDrive) and the shared Public desktop."""
    out = []
    if sys.platform == "win32":
        for csidl in (0x10, 0x19):         # CSIDL_DESKTOPDIRECTORY, CSIDL_COMMON_DESKTOPDIRECTORY
            buf = ctypes.create_unicode_buffer(520)
            if _shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and os.path.isdir(buf.value):
                out.append(buf.value)
    if not out:
        out.append(str(Path.home() / "Desktop"))
    return out


def _desktop_listview() -> int:
    """Explorer's desktop icon view (SysListView32 inside SHELLDLL_DefView)."""
    if _user32 is None:
        return 0
    progman = _user32.FindWindowW("Progman", None)
    defview = _user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None) if progman else None
    if not defview:
        worker = None
        while True:
            worker = _user32.FindWindowExW(None, worker, "WorkerW", None)
            if not worker:
                break
            defview = _user32.FindWindowExW(worker, None, "SHELLDLL_DefView", None)
            if defview:
                break
    if not defview:
        return 0
    lv = _user32.FindWindowExW(defview, None, "SysListView32", None)
    return int(lv or 0)


def _own_by_desktop(widget: QWidget, progman: int = 0):
    if _user32 is None:
        return
    progman = progman or int(_user32.FindWindowW("Progman", None) or 0)
    if not progman:
        return
    hwnd = int(widget.winId())
    if _user32.GetWindowLongPtrW(hwnd, -8) != progman:        # GWLP_HWNDPARENT = owner
        _user32.SetWindowLongPtrW(hwnd, -8, progman)


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(64)
    _user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]


FO_MOVE, FO_COPY, FO_DELETE = 1, 2, 3
FOF_ALLOWUNDO = 0x40


def shell_file_op(func: int, paths: List[str], dest: str = "") -> bool:
    """Move / copy / recycle with Windows' own dialogs (progress, replace?, confirm, undo)."""
    if sys.platform != "win32" or not paths:
        return False
    op = _SHFILEOPSTRUCTW()
    op.wFunc = func
    op.pFrom = "\0".join(os.path.normpath(p) for p in paths) + "\0"    # backslashes only
    op.pTo = (os.path.normpath(dest) + "\0") if dest else None
    op.fFlags = FOF_ALLOWUNDO
    return _shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
                ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]


def show_properties(path: str):
    if sys.platform != "win32":
        return
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x0000000C                # SEE_MASK_INVOKEIDLIST
    info.lpVerb = "properties"
    info.lpFile = path
    info.nShow = 5
    _shell32.ShellExecuteExW(ctypes.byref(info))


def _run_in_thread(fn, *args, done=None):
    def work():
        try:
            fn(*args)
        finally:
            if done is not None:
                done()
    threading.Thread(target=work, daemon=True, name="desktop-sections-fileop").start()


# ── icons and thumbnails ─────────────────────────────────────────────────────

class _Thumbs(QObject):
    """Image thumbnails, read on a worker thread so a big photo never stalls the desktop."""
    ready = Signal(str, float, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._q: "queue.Queue[Tuple[str, float, int]]" = queue.Queue()
        self._pending = set()
        threading.Thread(target=self._run, daemon=True, name="desktop-sections-thumbs").start()

    def request(self, path: str, mtime: float, px: int):
        key = (path, mtime)
        if key not in self._pending:
            self._pending.add(key)
            self._q.put((path, mtime, px))

    def _run(self):
        while True:
            path, mtime, px = self._q.get()
            img = QImage()
            try:
                if os.path.getsize(path) <= 60 * 1024 * 1024:
                    r = QImageReader(path)
                    r.setAutoTransform(True)
                    s = r.size()
                    if s.isValid() and s.width() > 0 and s.height() > 0:
                        k = px / max(s.width(), s.height())
                        if k < 1:
                            r.setScaledSize(QSize(max(1, int(s.width() * k)), max(1, int(s.height() * k))))
                    img = r.read()
            except OSError:
                pass
            self._pending.discard((path, mtime))
            self.ready.emit(path, mtime, img)


# ── one section box ──────────────────────────────────────────────────────────

class Section(QWidget):
    def __init__(self, mgr: "DesktopSections", gid: str):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnBottomHint)
        self.mgr = mgr
        self.gid = gid
        self.items: List[DeskItem] = []
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWindowTitle("Desktop Section")
        self.scroll = 0.0
        self.hover = -1
        self.selected: set = set()          # item keys
        self.anchor = -1
        self.drop_index = -1
        self._press: Optional[QPoint] = None
        self._press_mode = ""               # "move" | "resize" | "item"
        self._press_geo = QRect()
        self._press_item = -1
        self._peek = False                  # rolled up, opened while the mouse is over it
        self._editor: Optional[QLineEdit] = None

    def showEvent(self, e):
        super().showEvent(e)
        _own_by_desktop(self)

    # config shortcuts
    @property
    def group(self) -> dict:
        return self.mgr.group(self.gid)

    @property
    def rolled(self) -> bool:
        return bool(self.group.get("rolled")) and not self._peek

    # ── geometry ─────────────────────────────────────────────────────────────

    def cols(self) -> int:
        return max(1, (self.width() - PAD * 2) // CELL_W)

    def grid_rect(self) -> QRect:
        return QRect(PAD, TITLE_H, self.width() - PAD * 2, self.height() - TITLE_H - PAD // 2)

    def content_height(self) -> int:
        return math.ceil(len(self.items) / self.cols()) * CELL_H

    def max_scroll(self) -> float:
        return max(0.0, self.content_height() - self.grid_rect().height())

    def cell_rect(self, i: int) -> QRectF:
        cols, g = self.cols(), self.grid_rect()
        x0 = g.left() + (g.width() - cols * CELL_W) / 2.0
        return QRectF(x0 + (i % cols) * CELL_W, g.top() + (i // cols) * CELL_H - self.scroll, CELL_W, CELL_H)

    def index_at(self, pos: QPointF) -> int:
        if self.rolled or not self.grid_rect().contains(pos.toPoint()):
            return -1
        for i in range(len(self.items)):
            if self.cell_rect(i).adjusted(4, 2, -4, -2).contains(pos):
                return i
        return -1

    def insert_index_at(self, pos: QPointF) -> int:
        cols, g = self.cols(), self.grid_rect()
        x0 = g.left() + (g.width() - cols * CELL_W) / 2.0
        col = max(0, min(cols, int((pos.x() - x0 + CELL_W / 2) // CELL_W)))
        row = max(0, int((pos.y() - g.top() + self.scroll) // CELL_H))
        return max(0, min(len(self.items), row * cols + min(col, cols)))

    def apply_geometry(self, rect: Optional[QRect] = None):
        g = self.group
        if rect is None:
            pos, size = g.get("pos"), g.get("size")
            if not (isinstance(pos, list) and isinstance(size, list)):
                return
            rect = QRect(int(pos[0]), int(pos[1]), int(size[0]), int(size[1]))
        h = TITLE_H if self.rolled else rect.height()
        self.setGeometry(rect.x(), rect.y(), rect.width(), h)
        self.scroll = min(self.scroll, self.max_scroll())

    def set_items(self, items: List[DeskItem]):
        keys = {i.key for i in items}
        self.items = items
        self.selected &= keys
        self.scroll = min(self.scroll, self.max_scroll())
        self.update()

    # ── painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, QColor(16, 18, 26, 150 if not self.rolled else 175))
        drop_here = self.drop_index >= 0
        p.setPen(QPen(QColor(130, 160, 255, 200) if drop_here else QColor(255, 255, 255, 38), 1.0))
        p.drawPath(path)

        # title
        title_r = QRectF(12, 0, self.width() - 24, TITLE_H)
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255, 235))
        count = f"{len(self.items)}"
        fm = p.fontMetrics()
        p.drawText(title_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(self.group.get("title", ""), Qt.TextElideMode.ElideRight,
                                 int(title_r.width() - 44)))
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(255, 255, 255, 120))
        chevron = "▸" if self.group.get("rolled") else "▾"
        p.drawText(title_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{count}  {chevron}")
        if self.rolled:
            return
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(12, TITLE_H - 0.5), QPointF(self.width() - 12, TITLE_H - 0.5))

        g = self.grid_rect()
        p.save()
        p.setClipRect(g)
        if not self.items:
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor(255, 255, 255, 110))
            p.drawText(QRectF(g), Qt.AlignmentFlag.AlignCenter, "Drop files here")
        font = QFont("Segoe UI", 8)
        p.setFont(font)
        fm = QFontMetrics(font)
        dpr = self.devicePixelRatioF()
        for i, it in enumerate(self.items):
            c = self.cell_rect(i)
            if c.bottom() < g.top() or c.top() > g.bottom():
                continue
            box = c.adjusted(4, 2, -4, -2)
            if it.key in self.selected:
                p.setPen(QPen(QColor(140, 170, 255, 150), 1.0))
                p.setBrush(QColor(110, 140, 255, 70))
                p.drawRoundedRect(box, 8, 8)
            elif i == self.hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 28))
                p.drawRoundedRect(box, 8, 8)
            icon_r = QRectF(c.center().x() - ICON / 2, c.top() + 6, ICON, ICON)
            pm = self.mgr.icon_for(it, int(ICON * dpr * 1.2))
            if pm is not None and not pm.isNull():
                s = pm.size() / dpr
                k = min(ICON / max(1.0, s.width()), ICON / max(1.0, s.height()), 1.25)
                w, h = s.width() * k, s.height() * k
                target = QRectF(icon_r.center().x() - w / 2, icon_r.bottom() - h, w, h)
                if it.kind == "image" and self.mgr.has_thumb(it):
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(0, 0, 0, 70))
                    p.drawRoundedRect(target.adjusted(-1, 0, 2, 2), 3, 3)
                p.drawPixmap(target, pm, QRectF(pm.rect()))
                if it.kind == "image" and self.mgr.has_thumb(it):
                    p.setPen(QPen(QColor(255, 255, 255, 200), 1.0))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(target)
            text_r = QRectF(c.left() + 6, c.top() + ICON + 10, c.width() - 12, 30)
            lines = _two_lines(fm, it.label, int(text_r.width()))
            for n, line in enumerate(lines):
                lr = QRectF(text_r.left(), text_r.top() + n * 14, text_r.width(), 14)
                p.setPen(QColor(0, 0, 0, 170))
                p.drawText(lr.translated(0.8, 0.9), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line)
                p.setPen(QColor(255, 255, 255, 245))
                p.drawText(lr, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line)
        if self.drop_index >= 0 and self.items:
            i = self.drop_index
            c = self.cell_rect(min(i, len(self.items) - 1))
            x = c.left() + 2 if i < len(self.items) else c.right() - 2
            p.setPen(QPen(QColor(140, 170, 255), 2.0))
            p.drawLine(QPointF(x, c.top() + 6), QPointF(x, c.bottom() - 6))
        p.restore()

        # scrollbar + resize grip
        ms = self.max_scroll()
        if ms > 0:
            track = g.height()
            bar = max(24.0, track * g.height() / (g.height() + ms))
            y = g.top() + (track - bar) * (self.scroll / ms)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(QRectF(self.width() - 6, y, 3, bar), 1.5, 1.5)
        if self.underMouse():
            p.setPen(QPen(QColor(255, 255, 255, 90), 1.2))
            w, h = self.width(), self.height()
            for d in (4, 8):
                p.drawLine(QPointF(w - 4 - d, h - 4), QPointF(w - 4, h - 4 - d))

    # ── mouse ────────────────────────────────────────────────────────────────

    def _in_grip(self, pos: QPointF) -> bool:
        return not self.rolled and pos.x() >= self.width() - GRIP and pos.y() >= self.height() - GRIP

    def mousePressEvent(self, e):
        pos = e.position()
        self._close_editor(commit=True)
        if e.button() != Qt.MouseButton.LeftButton:
            if e.button() == Qt.MouseButton.RightButton:
                i = self.index_at(pos)
                if i >= 0 and self.items[i].key not in self.selected:
                    self.selected = {self.items[i].key}
                    self.update()
            return
        self._press = e.globalPosition().toPoint()
        self._press_geo = self.geometry()
        if pos.y() < TITLE_H:
            self._press_mode = "move"
        elif self._in_grip(pos):
            self._press_mode = "resize"
        else:
            i = self.index_at(pos)
            self._press_mode = "item"
            self._press_item = i
            ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if i < 0:
                if not ctrl:
                    self.selected.clear()
            elif shift and self.anchor >= 0:
                lo, hi = sorted((self.anchor, i))
                self.selected = {self.items[n].key for n in range(lo, hi + 1)}
            elif ctrl:
                self.selected ^= {self.items[i].key}
                self.anchor = i
            elif self.items[i].key not in self.selected:
                self.selected = {self.items[i].key}
                self.anchor = i
            self.mgr.clear_other_selections(self)
            self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._press is None:
            i = self.index_at(pos)
            if i != self.hover:
                self.hover = i
                self.update()
            if pos.y() < TITLE_H:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            elif self._in_grip(pos):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            else:
                self.unsetCursor()
            return
        delta = e.globalPosition().toPoint() - self._press
        if self._press_mode == "move":
            if delta.manhattanLength() > 3:
                self.move(self._press_geo.topLeft() + delta)
        elif self._press_mode == "resize":
            w = max(PAD * 2 + CELL_W, self._press_geo.width() + delta.x())
            h = max(TITLE_H + CELL_H + PAD, self._press_geo.height() + delta.y())
            self.resize(w, h)
            self.scroll = min(self.scroll, self.max_scroll())
        elif self._press_mode == "item" and self._press_item >= 0 and delta.manhattanLength() > 6:
            self._press = None
            self._start_drag()

    def mouseReleaseEvent(self, e):
        if self._press is None:
            return
        mode, moved = self._press_mode, self.geometry() != self._press_geo
        self._press = None
        if mode == "resize" and moved:
            cols = max(1, round((self.width() - PAD * 2) / CELL_W))
            rows = max(1, round((self.height() - TITLE_H - PAD) / CELL_H))
            self.resize(PAD * 2 + cols * CELL_W, TITLE_H + PAD + rows * CELL_H + PAD // 2)
        if mode in ("move", "resize") and moved:
            self.mgr.remember_geometry(self)
        elif mode == "item" and self._press_item >= 0 and not (
                e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            self.selected = {self.items[self._press_item].key}
            self.update()

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        if pos.y() < TITLE_H:
            self.mgr.set_rolled(self.gid, not self.group.get("rolled"))
            return
        i = self.index_at(pos)
        if i >= 0:
            self.mgr.open_items([self.items[i]])

    def wheelEvent(self, e):
        if self.rolled:
            return
        self.scroll = max(0.0, min(self.max_scroll(), self.scroll - e.angleDelta().y() * 0.5))
        self.hover = self.index_at(e.position())
        self.update()

    def enterEvent(self, e):
        if self.group.get("rolled") and not self._peek:
            self._peek = True               # rolled up: open while the mouse is over it
            self.apply_geometry()
        self.update()

    def leaveEvent(self, e):
        self.hover = -1
        if self._peek and self._editor is None and not self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            self._peek = False
            self.apply_geometry()
        self.update()

    def keyPressEvent(self, e):
        k = e.key()
        sel = self.selected_items()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and sel:
            self.mgr.open_items(sel)
        elif k == Qt.Key.Key_Delete and sel:
            self.mgr.delete_items(sel)
        elif k == Qt.Key.Key_F2 and len(sel) == 1 and sel[0].kind != "system":
            self.start_rename(sel[0])
        elif k == Qt.Key.Key_A and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selected = {i.key for i in self.items}
            self.update()
        elif k == Qt.Key.Key_C and e.modifiers() & Qt.KeyboardModifier.ControlModifier and sel:
            md = QMimeData()
            md.setUrls([QUrl.fromLocalFile(i.path) for i in sel])
            QGuiApplication.clipboard().setMimeData(md)
        elif k == Qt.Key.Key_Escape:
            self.selected.clear()
            self.update()
        else:
            super().keyPressEvent(e)

    def selected_items(self) -> List[DeskItem]:
        return [i for i in self.items if i.key in self.selected]

    # ── drag and drop ────────────────────────────────────────────────────────

    def _start_drag(self):
        sel = self.selected_items()
        if not sel:
            return
        md = QMimeData()
        files = [i for i in sel if i.kind != "system"]
        if files:
            md.setUrls([QUrl.fromLocalFile(i.path) for i in files])
        md.setData(MIME_ITEMS, "\n".join(i.path for i in sel).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(md)
        pm = self.mgr.icon_for(sel[0], ICON)
        if pm is not None and not pm.isNull():
            pm = pm.scaled(ICON, ICON, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(pm.width() // 2, pm.height() // 2))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction,
                  Qt.DropAction.MoveAction)
        self.mgr.refresh_soon()

    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasFormat(MIME_ITEMS) or (md.hasUrls() and any(u.isLocalFile() for u in md.urls())):
            e.acceptProposedAction()
            self.drop_index = self.insert_index_at(e.position())
            self.update()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()
        g = self.grid_rect()
        y = e.position().y()
        if y < g.top() + 18:
            self.scroll = max(0.0, self.scroll - 6)
        elif y > g.bottom() - 18:
            self.scroll = min(self.max_scroll(), self.scroll + 6)
        self.drop_index = self.insert_index_at(e.position())
        self.update()

    def dragLeaveEvent(self, _e):
        self.drop_index = -1
        self.update()

    def dropEvent(self, e):
        index = self.insert_index_at(e.position())
        self.drop_index = -1
        md = e.mimeData()
        target = self.index_at(e.position())
        if target >= 0 and self.items[target].is_recycle_bin:     # dropped on the Recycle Bin
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            _run_in_thread(shell_file_op, FO_DELETE, paths, done=lambda: QTimer.singleShot(0, self.mgr.refresh_soon))
            e.setDropAction(Qt.DropAction.LinkAction)
            e.accept()
            self.update()
            return
        if md.hasFormat(MIME_ITEMS):
            paths = bytes(md.data(MIME_ITEMS)).decode("utf-8").splitlines()
            self.mgr.move_to_section(paths, self.gid, index)
            e.setDropAction(Qt.DropAction.LinkAction)     # nothing for the source to delete
            e.accept()
        else:
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            copy = e.dropAction() == Qt.DropAction.CopyAction or bool(
                e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.mgr.bring_onto_desktop(paths, self.gid, copy)
            e.acceptProposedAction()
        self.update()

    # ── rename (items and the title) ─────────────────────────────────────────

    def start_rename(self, item: Optional[DeskItem] = None):
        self._close_editor(commit=False)
        ed = QLineEdit(self)
        ed.setStyleSheet("QLineEdit { background: rgba(20,22,32,235); color: white; border: 1px solid "
                         "rgba(140,170,255,200); border-radius: 6px; padding: 2px 6px; font: 9pt 'Segoe UI'; }")
        if item is None:
            ed.setText(self.group.get("title", ""))
            ed.setGeometry(8, 4, self.width() - 16, TITLE_H - 8)
            ed.selectAll()
        else:
            i = self.items.index(item)
            c = self.cell_rect(i)
            ed.setText(item.name if not item.is_dir else item.name)
            ed.setGeometry(int(c.left()) - 10, int(c.top() + ICON + 8), int(c.width()) + 20, 24)
            stem = os.path.splitext(item.name)[0] if not item.is_dir else item.name
            ed.setSelection(0, len(stem))
        ed.setProperty("target", item.path if item else "")
        ed.returnPressed.connect(lambda: self._close_editor(commit=True))
        ed.installEventFilter(self)
        ed.show()
        ed.setFocus()
        self.activateWindow()
        self._editor = ed

    def eventFilter(self, obj, e):
        if obj is self._editor:
            if e.type() == e.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
                self._close_editor(commit=False)
                return True
            if e.type() == e.Type.FocusOut:
                QTimer.singleShot(0, lambda: self._close_editor(commit=True))
        return super().eventFilter(obj, e)

    def _close_editor(self, commit: bool):
        ed, self._editor = self._editor, None
        if ed is None:
            return
        text, target = ed.text().strip(), ed.property("target")
        ed.hide()
        ed.deleteLater()
        if not commit or not text:
            return
        if target:
            self.mgr.rename_item(target, text)
        else:
            self.mgr.rename_section(self.gid, text)

    # ── menus ────────────────────────────────────────────────────────────────

    def contextMenuEvent(self, e):
        pos = QPointF(e.pos())
        i = self.index_at(pos)
        menu = QMenu(self)
        if i >= 0:
            sel = self.selected_items() or [self.items[i]]
            self.mgr.populate_item_menu(menu, self, sel)
        else:
            self.mgr.populate_section_menu(menu, self)
        menu.exec(e.globalPos())


def _two_lines(fm: QFontMetrics, text: str, width: int) -> List[str]:
    """Wrap a file name onto at most two centred lines, eliding the end of the second."""
    if fm.horizontalAdvance(text) <= width:
        return [text]
    # break after a space, or after - _ . when there is no space that fits
    first = rest = ""
    for seps in (" ", "-_."):
        cut = 0
        for n, ch in enumerate(text):
            if ch in seps and fm.horizontalAdvance(text[:n + 1].rstrip()) <= width:
                cut = n + 1
        if cut:
            first, rest = text[:cut].rstrip(), text[cut:].lstrip()
            break
    else:                                   # one long word: break it by characters
        cut = len(text)
        while cut > 1 and fm.horizontalAdvance(text[:cut]) > width:
            cut -= 1
        first, rest = text[:cut], text[cut:]
    if not rest:
        return [first]
    return [first, fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)]


# ── the manager ──────────────────────────────────────────────────────────────

class DesktopSections(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = self._load()
        self.sections: Dict[str, Section] = {}
        self.items: List[DeskItem] = []
        self.folders = desktop_folders()
        self._icons: Dict[Tuple[str, float, int], QPixmap] = {}
        self._thumbs: Dict[Tuple[str, float], QPixmap] = {}
        self._provider: Optional[QFileIconProvider] = None
        self._thumb_loader: Optional[_Thumbs] = None
        self._hid_icons = False
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(lambda _p: self.refresh_soon())
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._ticks = 0
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._teardown)
        if self.cfg.get("icons_hidden") and not self.cfg["enabled"]:
            self._show_windows_icons(True)            # left hidden by a crash: bring them back
        if self.cfg["enabled"]:
            QTimer.singleShot(0, self._start)

    # ── config ───────────────────────────────────────────────────────────────

    @staticmethod
    def _load() -> dict:
        cfg = {"enabled": False, "groups": [dict(g) for g in DEFAULT_GROUPS], "overrides": {},
               "icons_hidden": False}
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg["enabled"] = bool(data.get("enabled", False))
                cfg["icons_hidden"] = bool(data.get("icons_hidden", False))
                if isinstance(data.get("overrides"), dict):
                    cfg["overrides"] = {str(k): str(v) for k, v in data["overrides"].items()}
                groups = [g for g in data.get("groups", []) if isinstance(g, dict) and g.get("id")]
                if groups:
                    cfg["groups"] = groups
        except (OSError, ValueError):
            pass
        for g in cfg["groups"]:
            g.setdefault("title", g["id"].title())
            g.setdefault("kinds", [])
            g.setdefault("sort", "name")
            g.setdefault("order", [])
            g.setdefault("rolled", False)
        return cfg

    def save(self):
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")
            os.replace(tmp, CONFIG_PATH)
        except OSError as e:
            print(f"[desktop_sections] could not save settings: {e}")

    def group(self, gid: str) -> dict:
        for g in self.cfg["groups"]:
            if g["id"] == gid:
                return g
        return {"id": gid, "title": gid, "kinds": []}

    # ── on / off ─────────────────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return bool(self.cfg["enabled"])

    def set_enabled(self, on: bool):
        self.cfg["enabled"] = bool(on)
        self.save()
        if on:
            self._start()
        else:
            self._stop()

    def _start(self):
        if self._provider is None:
            self._provider = QFileIconProvider()
            self._thumb_loader = _Thumbs(self)
            self._thumb_loader.ready.connect(self._on_thumb)
        for f in self.folders:
            if f not in self._watcher.directories():
                self._watcher.addPath(f)
        self.refresh()
        self._hide_windows_icons()
        self._tick_timer.start(700)

    def _stop(self):
        self._tick_timer.stop()
        for s in list(self.sections.values()):
            s.close()
            s.deleteLater()
        self.sections.clear()
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        self._show_windows_icons()

    def _teardown(self):
        self._tick_timer.stop()
        self._show_windows_icons()

    def _hide_windows_icons(self):
        lv = _desktop_listview()
        if lv and _user32.IsWindowVisible(lv):
            _user32.ShowWindow(lv, 0)                  # SW_HIDE: icons only, files untouched
            self._hid_icons = True
            if not self.cfg.get("icons_hidden"):
                self.cfg["icons_hidden"] = True
                self.save()

    def _show_windows_icons(self, force: bool = False):
        if not (self._hid_icons or force or self.cfg.get("icons_hidden")):
            return
        lv = _desktop_listview()
        if lv:
            _user32.ShowWindow(lv, 5)                  # SW_SHOW
        self._hid_icons = False
        if self.cfg.get("icons_hidden"):
            self.cfg["icons_hidden"] = False
            self.save()

    # ── files → sections ─────────────────────────────────────────────────────

    def refresh_soon(self):
        self._refresh_timer.start(350)

    def refresh(self):
        if not self.enabled:
            return
        self.items = system_items() + scan(self.folders)
        live = {i.key for i in self.items}
        stale = [k for k in self.cfg["overrides"] if k not in live and not k.startswith("pending:")]
        if len(stale) > 200:                       # forget files long gone, a few at a time
            for k in stale[:100]:
                self.cfg["overrides"].pop(k, None)
        for k in [k for k in self.cfg["overrides"] if k.startswith("pending:")]:
            real = k[len("pending:"):]
            if real in live:                       # dropped files that have now arrived
                self.cfg["overrides"][real] = self.cfg["overrides"].pop(k)
        by_group = assign(self.items, self.cfg["groups"], self.cfg["overrides"])
        new_layout = []
        for g in self.cfg["groups"]:
            gid = g["id"]
            items = sort_items(by_group.get(gid, []), g.get("sort", "name"), g.get("order", []))
            keep = bool(items) or g.get("custom")
            sec = self.sections.get(gid)
            if not keep:
                if sec is not None:
                    sec.close()
                    sec.deleteLater()
                    del self.sections[gid]
                continue
            if sec is None:
                sec = Section(self, gid)
                self.sections[gid] = sec
                if not (isinstance(g.get("pos"), list) and isinstance(g.get("size"), list)):
                    new_layout.append(gid)
                else:
                    sec.apply_geometry()
                    if QGuiApplication.screenAt(sec.geometry().center()) is None:
                        new_layout.append(gid)          # its monitor is gone
                sec.set_items(items)
                if gid not in new_layout:
                    sec.show()
            else:
                sec.set_items(items)
        if new_layout:
            self._place_new(new_layout)

    def _place_new(self, gids: List[str]):
        """Put sections that have no saved place into free space, top-left first."""
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)
        taken = [s.geometry() for gid, s in self.sections.items() if gid not in gids and s.isVisible()]
        for gid in gids:
            sec = self.sections[gid]
            w, h = section_size(len(sec.items))
            spot = self._free_spot(area, QSize(w, h), taken)
            taken.append(spot)
            g = self.group(gid)
            g["pos"], g["size"] = [spot.x(), spot.y()], [spot.width(), spot.height()]
            sec.apply_geometry(spot)
            sec.show()
        self.save()

    @staticmethod
    def _free_spot(area: QRect, size: QSize, taken: List[QRect]) -> QRect:
        x = area.left() + 20
        while x + size.width() <= area.right():
            y = area.top() + 20
            while y + size.height() <= area.bottom():
                r = QRect(x, y, size.width(), size.height())
                hit = [t for t in taken if t.adjusted(-GAP, -GAP, GAP, GAP).intersects(r)]
                if not hit:
                    return r
                y = max(t.bottom() for t in hit) + GAP + 1
            x += 40
        return QRect(area.left() + 20, area.top() + 20, size.width(), size.height())

    def arrange(self):
        """Tidy every section into columns from the top-left (sizes reset to fit their files)."""
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)
        order = [g["id"] for g in self.cfg["groups"] if g["id"] in self.sections]
        sizes = [(gid, *section_size(len(self.sections[gid].items))) for gid in order]
        for gid, rect in auto_layout(sizes, area).items():
            g = self.group(gid)
            g["pos"], g["size"] = [rect.x(), rect.y()], [rect.width(), rect.height()]
            self.sections[gid].apply_geometry(rect)
        self.save()

    def remember_geometry(self, sec: Section):
        g = self.group(sec.gid)
        g["pos"] = [sec.x(), sec.y()]
        if not sec.rolled:
            g["size"] = [sec.width(), sec.height()]
        self.save()

    # ── icons ────────────────────────────────────────────────────────────────

    def icon_for(self, it: DeskItem, px: int) -> Optional[QPixmap]:
        if it.kind == "image":
            thumb = self._thumbs.get((it.path, it.mtime))
            if thumb is not None and not thumb.isNull():
                return thumb
            if self._thumb_loader is not None and (it.path, it.mtime) not in self._thumbs:
                self._thumbs[(it.path, it.mtime)] = QPixmap()        # asked for, not here yet
                self._thumb_loader.request(it.path, it.mtime, max(96, px * 2))
        key = (it.path, it.mtime, px)
        pm = self._icons.get(key)
        if pm is None and self._provider is not None:
            if it.kind == "system":
                kind = (QFileIconProvider.IconType.Trashcan if it.is_recycle_bin
                        else QFileIconProvider.IconType.Computer)
                pm = self._provider.icon(kind).pixmap(px, px)
            else:
                pm = self._provider.icon(QFileInfo(it.path)).pixmap(px, px)
            if len(self._icons) > 1500:
                self._icons.clear()
            self._icons[key] = pm
        return pm

    def has_thumb(self, it: DeskItem) -> bool:
        t = self._thumbs.get((it.path, it.mtime))
        return t is not None and not t.isNull()

    def _on_thumb(self, path: str, mtime: float, img: QImage):
        if img.isNull():
            return
        self._thumbs[(path, mtime)] = QPixmap.fromImage(img)
        for s in self.sections.values():
            if any(i.path == path for i in s.items):
                s.update()

    # ── actions ──────────────────────────────────────────────────────────────

    def open_items(self, items: List[DeskItem]):
        for it in items[:15]:
            try:
                if it.kind == "system":
                    subprocess.Popen(["explorer.exe", it.path])
                    continue
                os.startfile(it.path)
            except OSError as e:
                print(f"[desktop_sections] could not open {it.name}: {e}")

    def show_in_folder(self, it: DeskItem):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(it.path)])

    def delete_items(self, items: List[DeskItem]):
        paths = [i.path for i in items if i.kind != "system"]
        _run_in_thread(shell_file_op, FO_DELETE, paths)       # to the Recycle Bin, with undo

    def rename_item(self, path: str, new_name: str):
        if any(c in new_name for c in '\\/:*?"<>|'):
            return
        old = Path(path)
        is_dir = old.is_dir()
        # Explorer hides some extensions; keep the real one if it was left off
        if not is_dir and old.suffix and not new_name.lower().endswith(old.suffix.lower()) \
                and "." not in new_name:
            new_name += old.suffix
        target = old.with_name(new_name)
        if target == old or target.exists():
            return
        try:
            gid = self.cfg["overrides"].pop(os.path.normcase(os.path.normpath(str(old))), None)
            os.rename(old, target)
            if gid:
                self.cfg["overrides"][os.path.normcase(os.path.normpath(str(target)))] = gid
                self.save()
        except OSError as e:
            print(f"[desktop_sections] rename failed: {e}")
        self.refresh_soon()

    def move_to_section(self, paths: List[str], gid: str, index: int = -1):
        keys = [p.lower() if p.lower().startswith("shell:::") else os.path.normcase(os.path.normpath(p))
                for p in paths]
        for k in keys:
            self.cfg["overrides"][k] = gid
        g = self.group(gid)
        if index >= 0 and gid in self.sections:      # dropped at a spot: keep that order
            current = [i.key for i in self.sections[gid].items if i.key not in keys]
            before = [i.key for i in self.sections[gid].items[:index] if i.key not in keys]
            g["order"] = before + keys + current[len(before):]
            g["sort"] = "manual"
        self.save()
        self.refresh()

    def bring_onto_desktop(self, paths: List[str], gid: str, copy: bool):
        """Files dropped from Explorer: put them on the desktop, in this section."""
        dest = self.folders[0]
        here = [p for p in paths if os.path.normcase(os.path.dirname(os.path.normpath(p)))
                in {os.path.normcase(os.path.normpath(f)) for f in self.folders}]
        away = [p for p in paths if p not in here]
        if here:
            self.move_to_section(here, gid)
        if not away:
            return
        for p in away:
            k = os.path.normcase(os.path.normpath(os.path.join(dest, os.path.basename(p))))
            self.cfg["overrides"]["pending:" + k] = gid
        self.save()
        same_drive = all(os.path.splitdrive(p)[0].lower() == os.path.splitdrive(dest)[0].lower() for p in away)
        func = FO_COPY if (copy or not same_drive) else FO_MOVE
        _run_in_thread(shell_file_op, func, away, dest, done=lambda: QTimer.singleShot(0, self.refresh_soon))

    def new_folder(self, gid: str):
        base = os.path.join(self.folders[0], "New folder")
        path, n = base, 2
        while os.path.exists(path):
            path, n = f"{base} ({n})", n + 1
        try:
            os.mkdir(path)
        except OSError as e:
            print(f"[desktop_sections] could not make a folder: {e}")
            return
        self.cfg["overrides"][os.path.normcase(path)] = gid
        self.save()
        self.refresh()
        sec = self.sections.get(gid)
        if sec is not None:
            for it in sec.items:
                if it.key == os.path.normcase(path):
                    sec.selected = {it.key}
                    sec.start_rename(it)
                    break

    def new_section(self, near: Optional[QPoint] = None) -> str:
        n = 1
        while any(g["id"] == f"custom{n}" for g in self.cfg["groups"]):
            n += 1
        gid = f"custom{n}"
        g = {"id": gid, "title": "New Section", "kinds": [], "custom": True, "sort": "name",
             "order": [], "rolled": False}
        if near is not None:
            w, h = section_size(0)
            g["pos"], g["size"] = [near.x(), near.y()], [w, h]
        self.cfg["groups"].insert(len(self.cfg["groups"]) - 1, g)   # before "Other"
        self.save()
        self.refresh()
        sec = self.sections.get(gid)
        if sec is not None:
            sec.activateWindow()
            sec.start_rename(None)
        return gid

    def delete_section(self, gid: str):
        if gid == "other":
            return
        self.cfg["groups"] = [g for g in self.cfg["groups"] if g["id"] != gid]
        self.cfg["overrides"] = {k: v for k, v in self.cfg["overrides"].items() if v != gid}
        sec = self.sections.pop(gid, None)
        if sec is not None:
            sec.close()
            sec.deleteLater()
        self.save()
        self.refresh()

    def rename_section(self, gid: str, title: str):
        self.group(gid)["title"] = title[:40]
        self.save()
        if gid in self.sections:
            self.sections[gid].update()

    def set_sort(self, gid: str, mode: str):
        self.group(gid)["sort"] = mode
        self.save()
        self.refresh()

    def set_rolled(self, gid: str, rolled: bool):
        self.group(gid)["rolled"] = bool(rolled)
        self.save()
        sec = self.sections.get(gid)
        if sec is not None:
            sec._peek = False
            sec.apply_geometry()
            sec.update()

    def reset(self):
        """Back to the automatic sections (your own sections and moves are forgotten)."""
        for s in self.sections.values():
            s.close()
            s.deleteLater()
        self.sections.clear()
        self.cfg["groups"] = [dict(g) for g in DEFAULT_GROUPS]
        self._load_defaults_into(self.cfg["groups"])
        self.cfg["overrides"] = {}
        self.save()
        self.refresh()

    @staticmethod
    def _load_defaults_into(groups):
        for g in groups:
            g.setdefault("sort", "name")
            g.setdefault("order", [])
            g.setdefault("rolled", False)

    def clear_other_selections(self, keep: Section):
        for s in self.sections.values():
            if s is not keep and s.selected:
                s.selected.clear()
                s.update()

    # ── staying on the desktop ───────────────────────────────────────────────

    def _tick(self):
        self._ticks += 1
        if _user32 is None or not self.sections:
            return
        # Owned by the desktop window: always just above it, behind every app, and up
        # with it when Show Desktop (Win+D) brings the desktop forward. Explorer can be
        # restarted, so check the owner is still the live desktop.
        progman = _user32.FindWindowW("Progman", None)
        if progman:
            for s in self.sections.values():
                _own_by_desktop(s, int(progman))
        if self._ticks % 3 == 0:
            self._hide_windows_icons()          # Explorer restarted or refreshed: hide again

    # ── menus ────────────────────────────────────────────────────────────────

    def populate_menu(self, menu: QMenu):
        on = QAction("Organize Desktop into Sections", menu)
        on.setCheckable(True)
        on.setChecked(self.enabled)
        on.toggled.connect(self.set_enabled)
        menu.addAction(on)
        if not self.enabled:
            note = QAction("Sorts desktop files into boxes: Apps, Documents, Pictures…", menu)
            note.setEnabled(False)
            menu.addAction(note)
            return
        menu.addSeparator()
        menu.addAction("New Section", lambda: self.new_section(QCursor.pos()))
        menu.addAction("Arrange Sections", self.arrange)
        menu.addAction("Open Desktop Folder", lambda: os.startfile(self.folders[0]))
        menu.addSeparator()
        menu.addAction("Reset to Automatic Sections", self.reset)

    def populate_section_menu(self, menu: QMenu, sec: Section):
        g = self.group(sec.gid)
        menu.addAction("Rename Section…", lambda: sec.start_rename(None))
        sort = menu.addMenu("Sort By")
        for key, label in SORTS:
            a = QAction(label, sort)
            a.setCheckable(True)
            a.setChecked(g.get("sort", "name") == key)
            a.triggered.connect(lambda _=False, k=key: self.set_sort(sec.gid, k))
            sort.addAction(a)
        menu.addAction("Unroll" if g.get("rolled") else "Roll Up (double-click title)",
                       lambda: self.set_rolled(sec.gid, not g.get("rolled")))
        menu.addSeparator()
        menu.addAction("New Folder Here", lambda: self.new_folder(sec.gid))
        menu.addAction("New Section", lambda: self.new_section(sec.pos() + QPoint(sec.width() + GAP, 0)))
        if sec.gid != "other":
            menu.addAction("Delete Section (files stay on the desktop)", lambda: self.delete_section(sec.gid))
        menu.addSeparator()
        menu.addAction("Arrange Sections", self.arrange)
        menu.addAction("Open Desktop Folder", lambda: os.startfile(self.folders[0]))
        menu.addAction("Turn Off Desktop Sections", lambda: self.set_enabled(False))

    def empty_recycle_bin(self):
        if sys.platform == "win32":
            _run_in_thread(lambda: _shell32.SHEmptyRecycleBinW(None, None, 0))   # Windows asks first

    def populate_item_menu(self, menu: QMenu, sec: Section, items: List[DeskItem]):
        one = items[0] if len(items) == 1 else None
        menu.addAction("Open", lambda: self.open_items(items))
        if one is not None and one.kind == "system":
            if one.is_recycle_bin:
                menu.addAction("Empty Recycle Bin", self.empty_recycle_bin)
            move = menu.addMenu("Move to Section")
            for g in self.cfg["groups"]:
                if g["id"] != sec.gid:
                    move.addAction(g["title"], lambda gid=g["id"]: self.move_to_section([one.path], gid))
            return
        items = [i for i in items if i.kind != "system"]
        if not items:
            return
        if one is not None:
            menu.addAction("Open File Location", lambda: self.show_in_folder(one))
        move = menu.addMenu("Move to Section")
        for g in self.cfg["groups"]:
            if g["id"] != sec.gid:
                move.addAction(g["title"], lambda gid=g["id"]: self.move_to_section([i.path for i in items], gid))
        move.addSeparator()
        move.addAction("New Section…", lambda: self._move_to_new(items))
        menu.addSeparator()
        if one is not None:
            menu.addAction("Rename (F2)", lambda: sec.start_rename(one))
        menu.addAction("Delete (Del)", lambda: self.delete_items(items))
        if one is not None:
            menu.addSeparator()
            menu.addAction("Properties", lambda: show_properties(one.path))

    def _move_to_new(self, items: List[DeskItem]):
        gid = self.new_section(QCursor.pos())
        self.move_to_section([i.path for i in items], gid)


_instance: Optional[DesktopSections] = None


def install() -> Optional[DesktopSections]:
    global _instance
    if sys.platform != "win32":
        return None
    if _instance is None:
        _instance = DesktopSections(parent=QApplication.instance())
    return _instance


def manager() -> Optional[DesktopSections]:
    return _instance
