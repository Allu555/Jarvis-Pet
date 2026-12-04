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
import re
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
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QCursor, QDrag, QFont, QFontMetrics,
                           QGuiApplication, QIcon, QImage, QImageReader, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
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
CELL_W, CELL_H = 86, 92
ICON = 40
TITLE_H = 42
PAD = 10
GRIP = 14
DEFAULT_COLS = 4
DEFAULT_ROWS = 3
GAP = 14


# look: an accent colour and a Segoe Fluent Icons glyph per section
SECTION_STYLE = {
    "apps": ((139, 92, 246), "\uE71D"),
    "folders": ((245, 166, 35), "\uE8B7"),
    "documents": ((45, 212, 191), "\uE8A5"),
    "images": ((236, 72, 153), "\uEB9F"),
    "videos": ((239, 68, 68), "\uE714"),
    "music": ((34, 197, 94), "\uEC4F"),
    "archives": ((249, 115, 22), "\uE7B8"),
    "other": ((148, 163, 184), "\uE10C"),
}
CUSTOM_STYLE = ((59, 130, 246), "\uE734")
PALETTE = (("Violet", (139, 92, 246)), ("Blue", (59, 130, 246)), ("Sky", (56, 189, 248)),
           ("Teal", (45, 212, 191)), ("Green", (34, 197, 94)), ("Amber", (245, 166, 35)),
           ("Orange", (249, 115, 22)), ("Red", (239, 68, 68)), ("Pink", (236, 72, 153)),
           ("Slate", (148, 163, 184)))


# box themes: (name, top colour, bottom colour, glow strength); "glass" lets the blur through
THEMES = {
    "glass": "Frosted Glass",
    "dark": "Dark",
    "amoled": "AMOLED Black",
}


def theme_body(theme: str, glass: bool, glass_alpha: Tuple[int, int] = (105, 135),
               solid_alpha: Tuple[int, int] = (205, 228)) -> Tuple[QColor, QColor, float]:
    """The box fill (top, bottom) and how strong the accent glow is, for a theme."""
    if theme == "amoled":
        return QColor(0, 0, 0, 255), QColor(0, 0, 0, 255), 0.4
    if theme == "dark":
        return QColor(30, 32, 42, 246), QColor(16, 17, 23, 250), 0.7
    a1, a2 = glass_alpha if glass else solid_alpha
    return QColor(24, 26, 40, a1), QColor(10, 11, 18, a2), 1.0


def section_accent(group: dict) -> QColor:
    c = group.get("color")
    if isinstance(c, list) and len(c) == 3:
        return QColor(*[int(v) for v in c])
    return QColor(*SECTION_STYLE.get(group.get("id", ""), CUSTOM_STYLE)[0])


def section_glyph(group: dict) -> str:
    return SECTION_STYLE.get(group.get("id", ""), CUSTOM_STYLE)[1]


def _font(pt: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Smooth text (the app turns antialiasing off for its pixel-art pets)."""
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    f.setPointSizeF(pt)
    f.setWeight(weight)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def _glyph_font(pt: float) -> QFont:
    f = QFont()
    f.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
    f.setPointSizeF(pt)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def _alpha(c: QColor, a: int) -> QColor:
    return QColor(c.red(), c.green(), c.blue(), max(0, min(255, int(a))))


def _mix(a: QColor, b: QColor, t: float, alpha: int = 255) -> QColor:
    return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t), max(0, min(255, int(alpha))))


def _ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _styled_menu(parent: QWidget, acc: QColor) -> QMenu:
    menu = QMenu(parent)
    _style_one_menu(menu, acc)
    return menu


def _style_one_menu(menu: QMenu, acc: QColor):
    menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint
                        | Qt.WindowType.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    menu.setFont(_font(9))
    r, g, b = acc.red(), acc.green(), acc.blue()
    menu.setStyleSheet(f"""
        QMenu {{ background: rgba(20, 22, 32, 246); border: 1px solid rgba(255,255,255,34);
                 border-radius: 12px; padding: 6px; color: rgba(255,255,255,235); }}
        QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 7px; margin: 1px 0; }}
        QMenu::item:selected {{ background: rgba({r},{g},{b},120); color: white; }}
        QMenu::item:disabled {{ color: rgba(255,255,255,90); }}
        QMenu::separator {{ height: 1px; background: rgba(255,255,255,26); margin: 5px 10px; }}
        QMenu::icon {{ padding-left: 8px; }}
        QMenu::right-arrow {{ width: 8px; height: 8px; right: 10px; }}
    """)


def _style_submenus(menu: QMenu, acc: QColor):
    for sub in menu.findChildren(QMenu):
        _style_one_menu(sub, acc)


def _swatch(rgb) -> QIcon:
    pm = QPixmap(28, 28)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(255, 255, 255, 160), 2))
    p.setBrush(QColor(*rgb))
    p.drawEllipse(QRectF(4, 4, 20, 20))
    p.end()
    return QIcon(pm)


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


_WORD_SPLIT = re.compile(r"[\s\-_.,()\[\]{}+&]+")


def match_score(it: DeskItem, tokens: List[str]) -> int:
    """How well a file matches the search words; 0 means it doesn't. Every word has to be
    somewhere in the name (the label, or the real file name for hidden extensions)."""
    if not tokens:
        return 0
    label, name = it.label.lower(), it.name.lower()
    words = [w for w in _WORD_SPLIT.split(label) if w]
    score = 0
    for t in tokens:
        if label.startswith(t):
            score += 30
        elif any(w.startswith(t) for w in words):
            score += 20
        elif t in label:
            score += 10
        elif t in name:
            score += 6
        else:
            return 0
    if label == " ".join(tokens):
        score += 50
    return score


def match_ranges(label: str, tokens: List[str]) -> List[Tuple[int, int]]:
    """Where the search words are in ``label`` (start, end), merged, for highlighting."""
    low = label.lower()
    spans = []
    for t in tokens:
        i = low.find(t)
        if i >= 0:
            spans.append((i, i + len(t)))
    spans.sort()
    out: List[Tuple[int, int]] = []
    for a, b in spans:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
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


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class _WCA_DATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]


_swca = None


def _set_composition(hwnd: int, data) -> bool:
    """Our own handle on SetWindowCompositionAttribute: other modules (taskbar_service.py)
    set different argtypes on the shared ctypes.windll.user32 one."""
    global _swca
    if _swca is None:
        fn = ctypes.WinDLL("user32").SetWindowCompositionAttribute
        fn.argtypes = [wt.HWND, ctypes.POINTER(_WCA_DATA)]
        fn.restype = wt.BOOL
        _swca = fn
    return bool(_swca(wt.HWND(hwnd), ctypes.byref(data)))


def _enable_glass(hwnd: int) -> bool:
    """Windows 11: real frosted glass (acrylic blur of whatever is behind) with rounded corners.
    Returns False where that isn't available; the section then paints its own glass."""
    if sys.platform != "win32" or sys.getwindowsversion().build < 22000:
        return False
    try:
        acc = _ACCENT_POLICY(4, 2, 0x01000000, 0)        # ACCENT_ENABLE_ACRYLICBLURBEHIND, no tint
        data = _WCA_DATA(19, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p), ctypes.sizeof(acc))
        if not _set_composition(hwnd, data):
            return False
        dwm = ctypes.windll.dwmapi
        round_ = ctypes.c_int(2)                         # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(wt.HWND(hwnd), 33, ctypes.byref(round_), 4)
        none = ctypes.c_uint(0xFFFFFFFE)                 # DWMWA_COLOR_NONE: we draw our own border
        dwm.DwmSetWindowAttribute(wt.HWND(hwnd), 34, ctypes.byref(none), 4)
        return True
    except Exception as e:                               # never let the look break the sections
        print(f"[desktop_sections] glass unavailable: {e}")
        return False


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
    """One glass box on the desktop. Everything moving in it is driven by ``_anim_tick``,
    which runs at 60 fps only while something is still animating."""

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
        self.setFont(_font(9))
        self.scroll = 0.0
        self.scroll_target = 0.0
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
        self._glass = False
        # animation state
        self._hover_t: Dict[str, float] = {}
        self._press_key = ""
        self._press_t = 0.0
        self._bounces: Dict[str, float] = {}
        self._ripples: List[Tuple[str, QPointF, float]] = []
        self._win_hover_t = 0.0
        self._hdr_hover = ""                # "roll" | "more" | ""
        self._hdr_t = {"roll": 0.0, "more": 0.0, "find": 0.0}
        # search: matches glow, the rest fade; a rolled-up box with a match opens
        self._search_open = False
        self._search_t = 0.0
        self._dim_t = 0.0
        self._hits: set = set()
        self._flash: Dict[str, float] = {}
        self._full_h = 0
        self._h_cur = 0.0
        self._h_target = 0.0
        self._appear_at = 0.0
        self._last_t = time.monotonic()
        self._anim = QTimer(self)
        self._anim.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim.timeout.connect(self._anim_tick)

    def showEvent(self, e):
        super().showEvent(e)
        _own_by_desktop(self)
        if not self._glass:
            self._glass = _enable_glass(int(self.winId()))
        if not e.spontaneous():
            self._appear_at = time.monotonic()
            self._kick()

    # config shortcuts
    @property
    def group(self) -> dict:
        return self.mgr.group(self.gid)

    @property
    def rolled(self) -> bool:
        return bool(self.group.get("rolled")) and not self._peek and not self._search_open

    @property
    def accent(self) -> QColor:
        return self.mgr.accent_for(self.group)

    # ── geometry ─────────────────────────────────────────────────────────────

    def cols(self) -> int:
        return max(1, (self.width() - PAD * 2 + 10) // CELL_W)     # +10: sizes saved by older versions

    def grid_rect(self) -> QRect:
        h = max(self.height(), int(self._full_h or self.height()))
        return QRect(PAD, TITLE_H + 2, self.width() - PAD * 2, h - TITLE_H - 2 - PAD // 2)

    def content_height(self) -> int:
        return math.ceil(len(self.items) / self.cols()) * CELL_H

    def max_scroll(self) -> float:
        return max(0.0, self.content_height() - self.grid_rect().height())

    def cell_rect(self, i: int) -> QRectF:
        cols, g = self.cols(), self.grid_rect()
        x0 = g.left() + (g.width() - cols * CELL_W) / 2.0
        return QRectF(x0 + (i % cols) * CELL_W, g.top() + 2 + (i // cols) * CELL_H - self.scroll, CELL_W, CELL_H)

    def index_at(self, pos: QPointF) -> int:
        if self.rolled or self.height() <= TITLE_H + 4 or not self.grid_rect().contains(pos.toPoint()):
            return -1
        for i in range(len(self.items)):
            if self.cell_rect(i).adjusted(5, 3, -5, -3).contains(pos):
                return i
        return -1

    def insert_index_at(self, pos: QPointF) -> int:
        cols, g = self.cols(), self.grid_rect()
        x0 = g.left() + (g.width() - cols * CELL_W) / 2.0
        col = max(0, min(cols, int((pos.x() - x0 + CELL_W / 2) // CELL_W)))
        row = max(0, int((pos.y() - g.top() + self.scroll) // CELL_H))
        return max(0, min(len(self.items), row * cols + min(col, cols)))

    def apply_geometry(self, rect: Optional[QRect] = None, animate: bool = False):
        g = self.group
        if rect is None:
            pos, size = g.get("pos"), g.get("size")
            if not (isinstance(pos, list) and isinstance(size, list)):
                return
            rect = QRect(int(pos[0]), int(pos[1]), int(size[0]), int(size[1]))
        self._full_h = rect.height()
        self._h_target = float(TITLE_H if self.rolled else rect.height())
        if animate and self.isVisible():
            self.setGeometry(rect.x(), rect.y(), rect.width(), int(round(self._h_cur or self.height())))
            self._kick()
        else:
            self._h_cur = self._h_target
            self.setGeometry(rect.x(), rect.y(), rect.width(), int(self._h_target))
        self.scroll = self.scroll_target = min(self.scroll_target, self.max_scroll())

    def set_items(self, items: List[DeskItem]):
        keys = {i.key for i in items}
        self.items = items
        self.selected &= keys
        self.scroll_target = min(self.scroll_target, self.max_scroll())
        self.scroll = min(self.scroll, self.max_scroll())
        self.update()

    # ── search ───────────────────────────────────────────────────────────────

    def search_changed(self):
        """The search text changed: open a rolled-up box that has a match, scroll to the first."""
        q = bool(self.mgr.query)
        hits = [n for n, it in enumerate(self.items) if self.mgr.is_hit(it)] if q else []
        if q:
            self._hits = {self.items[n].key for n in hits}
        want = q and bool(hits) and bool(self.group.get("rolled"))
        if want != self._search_open:
            self._search_open = want
            self.apply_geometry(animate=True)
        if hits:
            self.ensure_visible(hits[0])
        self._kick()

    def ensure_visible(self, i: int):
        if not (0 <= i < len(self.items)):
            return
        top = (i // self.cols()) * CELL_H
        view = self.grid_rect().height() - 4
        if top < self.scroll_target:
            self.scroll_target = float(top)
        elif top + CELL_H > self.scroll_target + view:
            self.scroll_target = float(top + CELL_H - view)
        self.scroll_target = max(0.0, min(self.max_scroll(), self.scroll_target))
        self._kick()

    def reveal(self, key: str, select: bool = True, flash: bool = True):
        """Show one file: open the box if it is rolled up, scroll to it, select it, flash it."""
        i = next((n for n, it in enumerate(self.items) if it.key == key), -1)
        if i < 0:
            return
        if self.group.get("rolled") and not self._search_open:
            self._search_open = True
            self.apply_geometry(animate=True)
        self.ensure_visible(i)
        if select:
            self.selected = {key}
            self.anchor = i
        if flash:
            self._flash[key] = time.monotonic()
        self._kick()

    def settle(self):
        """Jump every animation to its end (used by tests and before saving sizes)."""
        self._h_cur = self._h_target
        if self.height() != int(self._h_target) and self._h_target:
            self.resize(self.width(), int(self._h_target))
        self.scroll = self.scroll_target
        self._appear_at = 0.0
        self._bounces.clear()
        self._ripples.clear()
        self._flash.clear()
        self._search_t = 1.0 if self.mgr.query else 0.0
        self._anim.stop()

    # ── animation ────────────────────────────────────────────────────────────

    def _kick(self):
        self._last_t = time.monotonic()
        if not self._anim.isActive():
            self._anim.start(16)
        self.update()

    def _anim_tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last_t)
        self._last_t = now
        busy = False

        def approach(v, target, speed):
            nonlocal busy
            if abs(target - v) < 0.004:
                return target
            busy = True
            return v + (target - v) * min(1.0, dt * speed)

        hovered = self.items[self.hover].key if 0 <= self.hover < len(self.items) else ""
        for k in set(self._hover_t) | ({hovered} if hovered else set()):
            v = approach(self._hover_t.get(k, 0.0), 1.0 if k == hovered else 0.0, 13.0)
            if v <= 0.0 and k != hovered:
                self._hover_t.pop(k, None)
            else:
                self._hover_t[k] = v
        self._press_t = approach(self._press_t, 1.0 if self._press_key else 0.0, 22.0)
        under = self.underMouse() or self._press is not None
        self._win_hover_t = approach(self._win_hover_t, 1.0 if under else 0.0, 9.0)
        for name in self._hdr_t:
            self._hdr_t[name] = approach(self._hdr_t[name], 1.0 if self._hdr_hover == name else 0.0, 14.0)
        self.scroll = approach(self.scroll, self.scroll_target, 16.0)
        searching = bool(self.mgr.query)
        self._search_t = approach(self._search_t, 1.0 if searching else 0.0, 10.0)
        self._dim_t = approach(self._dim_t, 1.0 if searching and not self._hits else 0.0, 9.0)
        if self._search_t <= 0.0 and not searching:
            self._hits = set()
        if abs(self._h_cur - self._h_target) > 0.5:
            self._h_cur = approach(self._h_cur, self._h_target, 14.0)
            self.resize(self.width(), max(TITLE_H, int(round(self._h_cur))))
            busy = True
        elif self._h_cur != self._h_target:
            self._h_cur = self._h_target
            self.resize(self.width(), int(self._h_target))
        self._bounces = {k: t for k, t in self._bounces.items() if now - t < 0.6}
        self._ripples = [r for r in self._ripples if now - r[2] < 0.55]
        self._flash = {k: t for k, t in self._flash.items() if now - t < 1.3}
        if self._bounces or self._ripples or self._flash or self.drop_index >= 0 or now - self._appear_at < 1.2:
            busy = True
        self.update()
        if not busy:
            self._anim.stop()

    def _appear(self) -> float:
        if not self._appear_at:
            return 1.0
        return _ease_out(min(1.0, (time.monotonic() - self._appear_at) / 0.45))

    # ── painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        acc = self.accent
        now = time.monotonic()
        appear = self._appear()
        hov = self._win_hover_t
        dim = 1.0 - 0.62 * self._dim_t
        p.setOpacity(dim)
        radius = 8.0 if self._glass else 14.0
        r = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        shape = QPainterPath()
        shape.addRoundedRect(r, radius, radius)

        # glass body: dark tint over the blur, an accent glow in the top-left corner
        top, bottom, gs = theme_body(self.mgr.theme, self._glass)
        body = QLinearGradient(0, 0, 0, h)
        body.setColorAt(0.0, top)
        body.setColorAt(1.0, bottom)
        p.fillPath(shape, body)
        glow = QRadialGradient(QPointF(28, 6), max(120.0, w * 0.85))
        glow.setColorAt(0.0, _alpha(acc, int((70 + 30 * hov) * gs)))
        glow.setColorAt(0.55, _alpha(acc, int(14 * gs)))
        glow.setColorAt(1.0, _alpha(acc, 0))
        p.fillPath(shape, glow)

        # border: light on top, fading down; the accent pulses while something is dragged over
        if self.drop_index >= 0:
            pulse = 0.5 + 0.5 * math.sin(now * 6.0)
            p.setPen(QPen(_alpha(acc, int(150 + 90 * pulse)), 2.0))
            p.drawPath(shape)
            inner = QPainterPath()
            inner.addRoundedRect(r.adjusted(2.5, 2.5, -2.5, -2.5), radius - 2, radius - 2)
            p.setPen(QPen(_alpha(acc, int(40 + 50 * pulse)), 4.0))
            p.drawPath(inner)
        else:
            edge = QLinearGradient(0, 0, 0, h)
            edge.setColorAt(0.0, QColor(255, 255, 255, int(70 + 50 * hov)))
            edge.setColorAt(0.35, QColor(255, 255, 255, int(26 + 20 * hov)))
            edge.setColorAt(1.0, QColor(255, 255, 255, int(14 + 14 * hov)))
            p.setPen(QPen(QBrush(edge), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(shape)

        p.save()
        p.setOpacity(appear * dim)
        p.translate(0, (1.0 - appear) * 8.0)
        self._paint_header(p, w, acc)
        p.restore()
        if h <= TITLE_H + 4:
            return

        g = self.grid_rect()
        layer = QImage(self.size() * self.devicePixelRatioF(), QImage.Format.Format_ARGB32_Premultiplied)
        layer.setDevicePixelRatio(self.devicePixelRatioF())
        layer.fill(Qt.GlobalColor.transparent)
        lp = QPainter(layer)
        lp.setRenderHints(p.renderHints())
        lp.setClipRect(QRect(0, g.top(), w, min(g.height(), h - g.top() - 2)))
        self._paint_items(lp, g, acc, now)
        # soft fade where the list runs under the header / off the bottom
        lp.setClipping(False)
        lp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        fade = QLinearGradient(0, g.top(), 0, min(h, g.bottom()))
        span = max(1.0, float(min(h, g.bottom()) - g.top()))
        top_f = min(0.5, 14.0 / span) if self.scroll > 1 else 0.0
        bot_f = min(0.5, 18.0 / span) if self.scroll < self.max_scroll() - 1 else 0.0
        fade.setColorAt(0.0, QColor(0, 0, 0, 0 if top_f else 255))
        if top_f:
            fade.setColorAt(top_f, QColor(0, 0, 0, 255))
        if bot_f:
            fade.setColorAt(1.0 - bot_f, QColor(0, 0, 0, 255))
        fade.setColorAt(1.0, QColor(0, 0, 0, 0 if bot_f else 255))
        lp.fillRect(QRect(0, g.top(), w, h - g.top()), fade)
        lp.end()
        p.save()
        p.setOpacity(appear * dim)
        p.translate(0, (1.0 - appear) * 12.0)
        p.drawImage(0, 0, layer)
        p.restore()

        # scrollbar + resize grip fade in with the mouse
        ms = self.max_scroll()
        vis_h = min(g.height(), h - g.top() - 4)
        if ms > 0 and vis_h > 30:
            bar = max(26.0, vis_h * vis_h / (vis_h + ms))
            y = g.top() + (vis_h - bar) * (self.scroll / ms)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(10 + 18 * hov)))
            p.drawRoundedRect(QRectF(w - 7, g.top() + 2, 3.0, vis_h - 4), 1.5, 1.5)
            p.setBrush(_mix(acc, QColor(255, 255, 255), 0.35, int(70 + 130 * hov)))
            p.drawRoundedRect(QRectF(w - 7, y, 3.0, bar), 1.5, 1.5)
        if hov > 0.02:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(130 * hov * dim)))
            for dx, dy in ((6, 6), (10, 6), (6, 10), (14, 6), (10, 10), (6, 14)):
                p.drawEllipse(QPointF(w - dx, h - dy), 1.1, 1.1)

    def _paint_header(self, p: QPainter, w: int, acc: QColor):
        style_glyph = section_glyph(self.group)
        badge = QRectF(12, (TITLE_H - 26) / 2.0, 26, 26)
        # glow behind the badge
        halo = QRadialGradient(badge.center(), 24)
        halo.setColorAt(0.0, _alpha(acc, 110))
        halo.setColorAt(1.0, _alpha(acc, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(badge.center(), 24, 24)
        bg = QLinearGradient(badge.topLeft(), badge.bottomRight())
        bg.setColorAt(0.0, _mix(acc, QColor(255, 255, 255), 0.28))
        bg.setColorAt(1.0, _mix(acc, QColor(0, 0, 0), 0.25))
        p.setBrush(bg)
        p.drawRoundedRect(badge, 8, 8)
        p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(badge.adjusted(0.5, 0.5, -0.5, -0.5), 7.5, 7.5)
        p.setFont(_glyph_font(11))
        p.setPen(QColor(255, 255, 255))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, style_glyph)

        # title + count pill
        p.setFont(_font(10, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        count = str(len(self.items))
        if self._search_t > 0.5 and self.mgr.query:
            count = f"{len(self._hits)} of {len(self.items)}"
        pill_font = _font(7.5, QFont.Weight.Bold)
        pill_w = QFontMetrics(pill_font).horizontalAdvance(count) + 14
        room = w - 46 - 100 - pill_w
        title = fm.elidedText(self.group.get("title", ""), Qt.TextElideMode.ElideRight, max(30, room))
        tx = 46.0
        p.setPen(QColor(0, 0, 0, 120))
        p.drawText(QRectF(tx + 0.6, 0.8, room + 10, TITLE_H), Qt.AlignmentFlag.AlignVCenter, title)
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(QRectF(tx, 0, room + 10, TITLE_H), Qt.AlignmentFlag.AlignVCenter, title)
        px = tx + fm.horizontalAdvance(title) + 8
        pill = QRectF(px, TITLE_H / 2.0 - 9, pill_w, 18)
        p.setPen(QPen(_alpha(acc, 120), 1.0))
        p.setBrush(_alpha(acc, 55))
        p.drawRoundedRect(pill, 9, 9)
        p.setFont(pill_font)
        p.setPen(_mix(acc, QColor(255, 255, 255), 0.6))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, count)

        # header buttons: roll (chevron) always faintly there, "more" appears on hover
        roll_r, more_r = self._hdr_rects()
        hov = self._win_hover_t
        for name, rect, glyph, base in (("find", self._find_rect(), "", 0.0),
                                        ("more", more_r, "", 0.0), ("roll", roll_r, "", 0.45)):
            t = self._hdr_t[name]
            vis = max(base, hov)
            if vis <= 0.02:
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(30 * t * vis)))
            p.drawRoundedRect(rect, 7, 7)
            p.save()
            p.translate(rect.center())
            if name == "roll":
                p.rotate(-90.0 * self._roll_progress())
            p.setFont(_glyph_font(9))
            p.setPen(QColor(255, 255, 255, int((150 + 100 * t) * vis)))
            p.drawText(QRectF(-12, -12, 24, 24), Qt.AlignmentFlag.AlignCenter, glyph)
            p.restore()

        # accent divider under the header
        if self.height() > TITLE_H + 2:
            line = QLinearGradient(12, 0, w - 12, 0)
            line.setColorAt(0.0, _alpha(acc, 150))
            line.setColorAt(0.45, QColor(255, 255, 255, 26))
            line.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setPen(QPen(QBrush(line), 1.0))
            p.drawLine(QPointF(12, TITLE_H - 0.5), QPointF(w - 12, TITLE_H - 0.5))

    def _roll_progress(self) -> float:
        full = max(TITLE_H + 1.0, float(self._full_h or self.height()))
        return max(0.0, min(1.0, 1.0 - (self._h_cur - TITLE_H) / (full - TITLE_H)))

    def _hdr_rects(self) -> Tuple[QRectF, QRectF]:
        w = self.width()
        top = (TITLE_H - 26) / 2.0
        return QRectF(w - 36, top, 26, 26), QRectF(w - 64, top, 26, 26)

    def _find_rect(self) -> QRectF:
        return QRectF(self.width() - 92, (TITLE_H - 26) / 2.0, 26, 26)

    def _paint_items(self, p: QPainter, g: QRect, acc: QColor, now: float):
        if not self.items:
            box = QRectF(g).adjusted(6, 8, -6, -8)
            pen = QPen(_alpha(acc, 120), 1.4, Qt.PenStyle.DashLine)
            pen.setDashPattern([4, 4])
            p.setPen(pen)
            p.setBrush(_alpha(acc, 16 if self.drop_index < 0 else 40))
            p.drawRoundedRect(box, 12, 12)
            p.setFont(_glyph_font(16))
            p.setPen(_mix(acc, QColor(255, 255, 255), 0.4))
            p.drawText(QRectF(box.left(), box.center().y() - 26, box.width(), 26),
                       Qt.AlignmentFlag.AlignCenter, "")
            p.setFont(_font(8.5))
            p.setPen(QColor(255, 255, 255, 160))
            p.drawText(QRectF(box.left(), box.center().y() + 2, box.width(), 20),
                       Qt.AlignmentFlag.AlignCenter, "Drop files here")
            return
        label_font = _font(8.5)
        fm = QFontMetrics(label_font)
        dpr = self.devicePixelRatioF()
        appear_age = now - self._appear_at if self._appear_at else 99.0
        st = self._search_t if self._hits or self.mgr.query else 0.0
        for i, it in enumerate(self.items):
            c = self.cell_rect(i)
            if c.bottom() < g.top() - 4 or c.top() > g.bottom() + 4:
                continue
            k = it.key
            # cascade in when the section appears
            fade_in = 1.0
            if appear_age < 1.2:
                fade_in = _ease_out(max(0.0, min(1.0, (appear_age - 0.10 - min(i, 30) * 0.022) / 0.30)))
                if fade_in <= 0.0:
                    continue
            hv = self._hover_t.get(k, 0.0)
            sel = k in self.selected
            press = self._press_t if k == self._press_key else 0.0
            hit = st > 0.0 and k in self._hits
            p.save()
            p.setOpacity(fade_in * (1.0 - 0.8 * st * max(0.0, 1.0 - hv) if st > 0.0 and not hit else 1.0))
            if fade_in < 1.0:
                p.translate(0, (1.0 - fade_in) * 10.0)
            tile = c.adjusted(5, 3, -5, -3)
            if hit and not sel:                 # search match: soft accent card
                fill = QLinearGradient(tile.topLeft(), tile.bottomLeft())
                fill.setColorAt(0.0, _alpha(acc, int(70 * st)))
                fill.setColorAt(1.0, _alpha(acc, int(22 * st)))
                p.setPen(QPen(_mix(acc, QColor(255, 255, 255), 0.3, int(170 * st)), 1.2))
                p.setBrush(fill)
                p.drawRoundedRect(tile, 10, 10)
            if k in self._flash:                # revealed from the search: a ring that rings out
                ft = (now - self._flash[k]) / 1.3
                for wave in (0.0, 0.28):
                    t = (ft - wave) / (1.0 - wave)
                    if 0.0 <= t <= 1.0:
                        grow = 2 + 9 * _ease_out(t)
                        p.setPen(QPen(_mix(acc, QColor(255, 255, 255), 0.45, int(230 * (1 - t))), 2.2))
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.drawRoundedRect(tile.adjusted(-grow, -grow, grow, grow), 10 + grow, 10 + grow)
            if sel:
                fill = QLinearGradient(tile.topLeft(), tile.bottomLeft())
                fill.setColorAt(0.0, _alpha(acc, 105))
                fill.setColorAt(1.0, _alpha(acc, 55))
                p.setPen(QPen(_alpha(acc, 60), 4.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(tile.adjusted(-1, -1, 1, 1), 11, 11)
                p.setPen(QPen(_mix(acc, QColor(255, 255, 255), 0.35, 220), 1.0))
                p.setBrush(fill)
                p.drawRoundedRect(tile, 10, 10)
            elif hv > 0.01 and not hit:
                fill = QLinearGradient(tile.topLeft(), tile.bottomLeft())
                fill.setColorAt(0.0, QColor(255, 255, 255, int(34 * hv)))
                fill.setColorAt(1.0, QColor(255, 255, 255, int(12 * hv)))
                p.setPen(QPen(QColor(255, 255, 255, int(46 * hv)), 1.0))
                p.setBrush(fill)
                p.drawRoundedRect(tile, 10, 10)
            # ripple from a click
            for rk, rpos, rt in self._ripples:
                if rk == k:
                    t = (now - rt) / 0.55
                    clip = QPainterPath()
                    clip.addRoundedRect(tile, 10, 10)
                    p.save()
                    p.setClipPath(clip, Qt.ClipOperation.IntersectClip)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(_alpha(_mix(acc, QColor(255, 255, 255), 0.5), int(110 * (1 - t))))
                    p.drawEllipse(rpos, 8 + 70 * _ease_out(t), 8 + 70 * _ease_out(t))
                    p.restore()
            # icon: lifts and grows on hover, dips when pressed, bounces when opened
            bounce = 0.0
            if k in self._bounces:
                bt = now - self._bounces[k]
                bounce = math.exp(-bt * 7.0) * math.sin(bt * 22.0)
            lift = -3.5 * hv - 6.0 * max(0.0, bounce)
            scale = 1.0 + 0.09 * hv - 0.07 * press + 0.12 * bounce
            icx, icy = c.center().x(), c.top() + 10 + ICON / 2.0
            if hv > 0.01 or sel or hit:
                halo = QRadialGradient(QPointF(icx, icy), ICON * 0.9)
                halo.setColorAt(0.0, _alpha(acc, int(95 * max(hv, 0.6 if sel else 0.0, 0.55 * st if hit else 0.0))))
                halo.setColorAt(1.0, _alpha(acc, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(icx, icy), ICON * 0.9, ICON * 0.9)
            shadow = QRadialGradient(QPointF(icx, icy + ICON / 2.0 + 3), ICON * 0.45)
            shadow.setColorAt(0.0, QColor(0, 0, 0, int(90 - 30 * hv)))
            shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(shadow)
            p.drawEllipse(QPointF(icx, icy + ICON / 2.0 + 3), ICON * 0.45 * (1 - 0.15 * hv), 4.0)
            pm = self.mgr.icon_for(it, int(ICON * dpr * 1.25))
            if pm is not None and not pm.isNull():
                s = pm.size() / dpr
                fit = min(ICON / max(1.0, s.width()), ICON / max(1.0, s.height()), 1.3)
                iw, ih = s.width() * fit * scale, s.height() * fit * scale
                target = QRectF(icx - iw / 2, icy + ICON / 2.0 - ih + lift, iw, ih)
                thumb = it.kind == "image" and self.mgr.has_thumb(it)
                if thumb:
                    frame = QPainterPath()
                    frame.addRoundedRect(target, 4, 4)
                    p.save()
                    p.setClipPath(frame, Qt.ClipOperation.IntersectClip)
                    p.drawPixmap(target, pm, QRectF(pm.rect()))
                    p.restore()
                    p.setPen(QPen(QColor(255, 255, 255, 210), 1.2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(frame)
                else:
                    p.drawPixmap(target, pm, QRectF(pm.rect()))
            # label
            p.setFont(label_font)
            text_r = QRectF(c.left() + 5, c.top() + ICON + 15, c.width() - 10, 30)
            for n, line in enumerate(_two_lines(fm, it.label, int(text_r.width()))):
                lr = QRectF(text_r.left(), text_r.top() + n * 14, text_r.width(), 14)
                p.setPen(QColor(0, 0, 0, 190))
                p.drawText(lr.translated(0.7, 1.0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line)
                p.setPen(QColor(255, 255, 255, 250 if (sel or hv > 0.5) else 232))
                p.drawText(lr, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line)
            p.restore()
        # insertion caret while dragging
        if self.drop_index >= 0:
            i = self.drop_index
            c = self.cell_rect(min(i, len(self.items) - 1))
            x = c.left() + 3 if i < len(self.items) else c.right() - 3
            pulse = 0.5 + 0.5 * math.sin(now * 8.0)
            p.setPen(QPen(_alpha(acc, int(60 + 60 * pulse)), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, c.top() + 10), QPointF(x, c.bottom() - 12))
            p.setPen(QPen(_mix(acc, QColor(255, 255, 255), 0.3), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, c.top() + 10), QPointF(x, c.bottom() - 12))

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
                    self._kick()
            return
        roll_r, more_r = self._hdr_rects()
        if roll_r.contains(pos):
            self.mgr.set_rolled(self.gid, not self.group.get("rolled"))
            return
        if self._find_rect().contains(pos) and self._win_hover_t > 0.3:
            self.mgr.open_search("")
            return
        if more_r.contains(pos) and self._win_hover_t > 0.3:
            menu = _styled_menu(self, self.accent)
            self.mgr.populate_section_menu(menu, self)
            _style_submenus(menu, self.accent)
            menu.exec(self.mapToGlobal(more_r.bottomLeft().toPoint() + QPoint(0, 4)))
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
            else:
                self._press_key = self.items[i].key
                self._ripples.append((self.items[i].key, QPointF(pos), time.monotonic()))
                if shift and self.anchor >= 0:
                    lo, hi = sorted((self.anchor, i))
                    self.selected = {self.items[n].key for n in range(lo, hi + 1)}
                elif ctrl:
                    self.selected ^= {self.items[i].key}
                    self.anchor = i
                elif self.items[i].key not in self.selected:
                    self.selected = {self.items[i].key}
                    self.anchor = i
            self.mgr.clear_other_selections(self)
        self._kick()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._press is None:
            i = self.index_at(pos)
            roll_r, more_r = self._hdr_rects()
            hdr = ("roll" if roll_r.contains(pos) else "more" if more_r.contains(pos)
                   else "find" if self._find_rect().contains(pos) else "")
            if i != self.hover or hdr != self._hdr_hover:
                self.hover, self._hdr_hover = i, hdr
                self._kick()
            if hdr:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            elif pos.y() < TITLE_H:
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
            self._full_h = self._h_cur = self._h_target = h
            self.scroll = self.scroll_target = min(self.scroll_target, self.max_scroll())
        elif self._press_mode == "item" and self._press_item >= 0 and delta.manhattanLength() > 6:
            self._press = None
            self._press_key = ""
            self._start_drag()

    def mouseReleaseEvent(self, e):
        self._press_key = ""
        if self._press is None:
            self._kick()
            return
        mode, moved = self._press_mode, self.geometry() != self._press_geo
        self._press = None
        if mode == "resize" and moved:
            cols = max(1, round((self.width() - PAD * 2) / CELL_W))
            rows = max(1, round((self.height() - TITLE_H - PAD) / CELL_H))
            h = TITLE_H + PAD + rows * CELL_H + PAD // 2
            self.resize(PAD * 2 + cols * CELL_W, h)
            self._full_h = self._h_cur = self._h_target = h
        if mode in ("move", "resize") and moved:
            self.mgr.remember_geometry(self)
        elif mode == "item" and self._press_item >= 0 and not (
                e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            self.selected = {self.items[self._press_item].key}
        self._kick()

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        roll_r, more_r = self._hdr_rects()
        if roll_r.contains(pos) or more_r.contains(pos) or self._find_rect().contains(pos):
            return
        if pos.y() < TITLE_H:
            self.mgr.set_rolled(self.gid, not self.group.get("rolled"))
            return
        i = self.index_at(pos)
        if i >= 0:
            self._bounces[self.items[i].key] = time.monotonic()
            self._kick()
            self.mgr.open_items([self.items[i]])

    def wheelEvent(self, e):
        if self.rolled:
            return
        self.scroll_target = max(0.0, min(self.max_scroll(), self.scroll_target - e.angleDelta().y() * 0.6))
        self.hover = -1
        self._kick()

    def enterEvent(self, e):
        if self.group.get("rolled") and not self._peek:
            self._peek = True               # rolled up: open while the mouse is over it
            self.apply_geometry(animate=True)
        self._kick()

    def leaveEvent(self, e):
        self.hover = -1
        self._hdr_hover = ""
        if self._peek and self._editor is None and not self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            self._peek = False
            self.apply_geometry(animate=True)
        self._kick()

    def keyPressEvent(self, e):
        k = e.key()
        sel = self.selected_items()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and sel:
            for it in sel:
                self._bounces[it.key] = time.monotonic()
            self._kick()
            self.mgr.open_items(sel)
        elif k == Qt.Key.Key_Delete and sel:
            self.mgr.delete_items(sel)
        elif k == Qt.Key.Key_F2 and len(sel) == 1 and sel[0].kind != "system":
            self.start_rename(sel[0])
        elif k == Qt.Key.Key_A and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selected = {i.key for i in self.items}
            self._kick()
        elif k == Qt.Key.Key_C and e.modifiers() & Qt.KeyboardModifier.ControlModifier and sel:
            md = QMimeData()
            md.setUrls([QUrl.fromLocalFile(i.path) for i in sel if i.kind != "system"])
            QGuiApplication.clipboard().setMimeData(md)
        elif k == Qt.Key.Key_Escape:
            self.selected.clear()
            self._kick()
        elif k == Qt.Key.Key_F and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.mgr.open_search("")
        elif (e.text() and e.text().isprintable() and not e.text().isspace() and not e.modifiers()
              & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            self.mgr.open_search(e.text())          # just start typing to search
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
        drag.setPixmap(self._drag_pixmap(sel))
        drag.setHotSpot(QPoint(28, 28))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction,
                  Qt.DropAction.MoveAction)
        self.mgr.refresh_soon()

    def _drag_pixmap(self, sel: List[DeskItem]) -> QPixmap:
        """The dragged icons as a little fanned stack, with a count badge for several."""
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(84 * dpr), int(72 * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        for n, it in enumerate(reversed(sel[:3])):
            icon = self.mgr.icon_for(it, int(ICON * dpr * 1.25))
            if icon is None or icon.isNull():
                continue
            p.save()
            p.translate(28, 30)
            p.rotate((len(sel[:3]) - 1 - n) * -7.0)
            p.setOpacity(0.92)
            p.drawPixmap(QRectF(-22, -22, 44, 44), icon, QRectF(icon.rect()))
            p.restore()
        if len(sel) > 1:
            acc = self.accent
            badge = QRectF(44, 4, 28, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(acc)
            p.drawRoundedRect(badge, 10, 10)
            p.setFont(_font(8, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(len(sel)))
        p.end()
        return pm

    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasFormat(MIME_ITEMS) or (md.hasUrls() and any(u.isLocalFile() for u in md.urls())):
            e.acceptProposedAction()
            self.drop_index = self.insert_index_at(e.position())
            self._kick()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()
        g = self.grid_rect()
        y = e.position().y()
        if y < g.top() + 20:
            self.scroll_target = max(0.0, self.scroll_target - 10)
        elif y > min(self.height(), g.bottom()) - 20:
            self.scroll_target = min(self.max_scroll(), self.scroll_target + 10)
        self.drop_index = self.insert_index_at(e.position())
        self._kick()

    def dragLeaveEvent(self, _e):
        self.drop_index = -1
        self._kick()

    def dropEvent(self, e):
        index = self.insert_index_at(e.position())
        self.drop_index = -1
        md = e.mimeData()
        target = self.index_at(e.position())
        if target >= 0 and self.items[target].is_recycle_bin:     # dropped on the Recycle Bin
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            self._bounces[self.items[target].key] = time.monotonic()
            _run_in_thread(shell_file_op, FO_DELETE, paths, done=lambda: QTimer.singleShot(0, self.mgr.refresh_soon))
            e.setDropAction(Qt.DropAction.LinkAction)
            e.accept()
            self._kick()
            return
        if md.hasFormat(MIME_ITEMS):
            paths = bytes(md.data(MIME_ITEMS)).decode("utf-8").splitlines()
            self.mgr.move_to_section(paths, self.gid, index)
            for k in (p.lower() if p.lower().startswith("shell:::") else os.path.normcase(os.path.normpath(p))
                      for p in paths):
                self._bounces[k] = time.monotonic()
            e.setDropAction(Qt.DropAction.LinkAction)     # nothing for the source to delete
            e.accept()
        else:
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            copy = e.dropAction() == Qt.DropAction.CopyAction or bool(
                e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.mgr.bring_onto_desktop(paths, self.gid, copy)
            e.acceptProposedAction()
        self._kick()

    # ── rename (items and the title) ─────────────────────────────────────────

    def start_rename(self, item: Optional[DeskItem] = None):
        self._close_editor(commit=False)
        ed = QLineEdit(self)
        ed.setFont(_font(9))
        acc = self.accent
        ed.setStyleSheet("QLineEdit { background: rgba(18,20,30,240); color: white; border: 1px solid "
                         f"rgba({acc.red()},{acc.green()},{acc.blue()},220); border-radius: 7px; "
                         "padding: 2px 7px; selection-background-color: "
                         f"rgba({acc.red()},{acc.green()},{acc.blue()},170); }}")
        if item is None:
            ed.setText(self.group.get("title", ""))
            ed.setGeometry(42, 7, self.width() - 112, TITLE_H - 14)
            ed.selectAll()
        else:
            i = self.items.index(item)
            c = self.cell_rect(i)
            ed.setText(item.name)
            ed.setGeometry(int(c.left()) - 8, int(c.top() + ICON + 12), int(c.width()) + 16, 26)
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
        menu = _styled_menu(self, self.accent)
        if i >= 0:
            sel = self.selected_items() or [self.items[i]]
            self.mgr.populate_item_menu(menu, self, sel)
        else:
            self.mgr.populate_section_menu(menu, self)
        _style_submenus(menu, self.accent)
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
        self.query = ""                              # the desktop search text
        self._hits: set = set()
        self._gid_of: Dict[str, str] = {}
        self._search = None                          # desktop_search.DesktopSearch, made on first use
        self.hotkey = ""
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
                if data.get("theme") in THEMES:
                    cfg["theme"] = data["theme"]
                c = data.get("all_color")
                if isinstance(c, list) and len(c) == 3:
                    cfg["all_color"] = [int(v) for v in c]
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
        if not self.hotkey:
            import desktop_search
            self.hotkey = desktop_search.register_hotkey(self.open_search)

    def _stop(self):
        self._tick_timer.stop()
        if self._search is not None:
            self._search.hide()
        if self.hotkey:
            import desktop_search
            desktop_search.unregister_hotkey()
            self.hotkey = ""
        for s in list(self.sections.values()):
            s.close()
            s.deleteLater()
        self.sections.clear()
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        self._show_windows_icons()

    def _teardown(self):
        self._tick_timer.stop()
        if self.hotkey:
            import desktop_search
            desktop_search.unregister_hotkey()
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
        self._gid_of = {it.key: gid for gid, lst in by_group.items() for it in lst}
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
        if self.query:
            self.set_query(self.query)
        if self._search is not None and self._search.isVisible():
            self._search.requery()

    # ── search ───────────────────────────────────────────────────────────────

    def search(self, text: str, limit: int = 60) -> List[Tuple[DeskItem, str, int]]:
        """(file, section id, score) for every file matching ``text``, best first."""
        tokens = text.lower().split()
        out = []
        for it in self.items:
            gid = self._gid_of.get(it.key)
            if gid in self.sections:
                score = match_score(it, tokens)
                if score:
                    out.append((it, gid, score))
        out.sort(key=lambda r: (-r[2], r[0].label.lower()))
        return out[:limit]

    def recent(self, n: int = 6) -> List[Tuple[DeskItem, str, int]]:
        files = [it for it in self.items if it.kind != "system" and self._gid_of.get(it.key) in self.sections]
        files.sort(key=lambda i: -i.mtime)
        return [(it, self._gid_of[it.key], 0) for it in files[:n]]

    def set_query(self, text: str):
        """Light up the matching files in every box (empty text: back to normal)."""
        self.query = text.strip()
        self._hits = {it.key for it, _g, _s in self.search(self.query, limit=1 << 30)} if self.query else set()
        for sec in self.sections.values():
            sec.search_changed()

    def is_hit(self, it: DeskItem) -> bool:
        return not self.query or it.key in self._hits

    def section_of(self, it: DeskItem) -> Optional[Section]:
        return self.sections.get(self._gid_of.get(it.key, ""))

    def reveal(self, it: DeskItem, select: bool = True, flash: bool = True) -> Optional[Section]:
        sec = self.section_of(it)
        if sec is not None:
            sec.reveal(it.key, select, flash)
            if select:
                self.clear_other_selections(sec)
        return sec

    def open_search(self, text: str = ""):
        if not self.enabled:
            return
        if self._search is None:
            import desktop_search
            self._search = desktop_search.DesktopSearch(self)
        self._search.popup(text)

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
        g["size"] = [sec.width(), int(sec._full_h or sec.height())]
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
            sec.apply_geometry(animate=True)

    @property
    def theme(self) -> str:
        t = self.cfg.get("theme", "glass")
        return t if t in THEMES else "glass"

    def set_theme(self, theme: str):
        if theme not in THEMES:
            return
        self.cfg["theme"] = theme
        self.save()
        for sec in self.sections.values():
            sec.update()
        if self._search is not None:
            self._search.update()

    def accent_for(self, group: dict) -> QColor:
        """A box's colour: the one colour for all boxes if set, else its own."""
        c = self.cfg.get("all_color")
        if isinstance(c, list) and len(c) == 3:
            return QColor(*c)
        return section_accent(group)

    def set_all_color(self, rgb):
        if rgb is None:
            self.cfg.pop("all_color", None)
        else:
            self.cfg["all_color"] = list(rgb)
        self.save()
        for sec in self.sections.values():
            sec.update()
        if self._search is not None:
            self._search.update()

    def _theme_menu(self, menu: QMenu):
        sub = menu.addMenu("Theme")
        group = QActionGroup(sub)
        for key, name in THEMES.items():
            a = QAction(name, sub)
            a.setCheckable(True)
            a.setChecked(self.theme == key)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            group.addAction(a)
            sub.addAction(a)
        colors = menu.addMenu("Color for All Boxes")
        cur = self.cfg.get("all_color")
        own = QAction("Each Box Its Own Color", colors)
        own.setCheckable(True)
        own.setChecked(not cur)
        own.triggered.connect(lambda _=False: self.set_all_color(None))
        colors.addAction(own)
        colors.addSeparator()
        for name, rgb in PALETTE:
            a = QAction(_swatch(rgb), name, colors)
            a.setCheckable(True)
            a.setChecked(bool(cur) and tuple(cur) == rgb)
            a.triggered.connect(lambda _=False, c=rgb: self.set_all_color(c))
            colors.addAction(a)

    def set_color(self, gid: str, rgb):
        g = self.group(gid)
        if rgb is None:
            g.pop("color", None)
        else:
            g["color"] = list(rgb)
        self.save()
        if gid in self.sections:
            self.sections[gid]._kick()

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
        menu.addAction("Search Desktop…" + (f"  ({self.hotkey})" if self.hotkey else ""),
                       lambda: self.open_search(""))
        menu.addAction("New Section", lambda: self.new_section(QCursor.pos()))
        self._theme_menu(menu)
        menu.addAction("Arrange Sections", self.arrange)
        menu.addAction("Open Desktop Folder", lambda: os.startfile(self.folders[0]))
        menu.addSeparator()
        menu.addAction("Reset to Automatic Sections", self.reset)

    def populate_section_menu(self, menu: QMenu, sec: Section):
        g = self.group(sec.gid)
        menu.addAction("Search Desktop…  (Ctrl+F)", lambda: self.open_search(""))
        menu.addSeparator()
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
        colors = menu.addMenu("Color")
        current = self.accent_for(g)
        for name, rgb in PALETTE:
            a = QAction(_swatch(rgb), name, colors)
            a.setCheckable(True)
            a.setChecked((current.red(), current.green(), current.blue()) == rgb)
            a.triggered.connect(lambda _=False, c=rgb: self.set_color(sec.gid, c))
            colors.addAction(a)
        if "color" in g:
            colors.addSeparator()
            colors.addAction("Default", lambda: self.set_color(sec.gid, None))
        self._theme_menu(menu)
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
