"""
Game mode: when a game owns the screen, PixelPet gets out of the way.

While it is on, the pets are hidden and their animation loop stops, the Origin
Island and the desktop widgets are hidden, and the live wallpaper is paused.
Everything comes back as it was when the game closes or loses focus.

Detection ("auto"), checked every 2 seconds:
  • Windows reports an exclusive full-screen Direct3D app, or
  • the window in front covers its whole monitor with no title bar
    (borderless full-screen), and it isn't a browser, a video player or
    something else that is often full screen without being a game.
A change only counts after it is seen twice in a row, so an alt-tab or a
loading screen doesn't make things flicker.

The mode is kept in settings as ``game_mode``: "auto" or "off". "Game Mode
On Now" in the menus forces it on until switched off (not saved).
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes as wt
from typing import List, Optional

from PySide6.QtCore import QObject, QTimer, Signal

POLL_MS = 2000
CONFIRM_POLLS = 2

# Often full screen, but not games: browsers (YouTube), players, slides, shell.
NOT_GAMES = {
    "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "applicationframehost.exe", "lockapp.exe", "textinputhost.exe",
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe",
    "vivaldi.exe", "arc.exe", "iexplore.exe", "zen.exe",
    "vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe", "potplayermini64.exe",
    "potplayermini.exe", "wmplayer.exe", "mpv.exe", "kmplayer.exe", "video.ui.exe",
    "microsoft.media.player.exe", "spotify.exe", "netflix.exe",
    "powerpnt.exe", "teams.exe", "ms-teams.exe", "zoom.exe", "obs64.exe",
    "code.exe", "windowsterminal.exe", "mstsc.exe", "msrdc.exe",
    "pythonw.exe", "python.exe",
}

QUNS_RUNNING_D3D_FULL_SCREEN = 3
WS_CAPTION = 0x00C00000
GWL_STYLE = -16

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _shell32 = ctypes.windll.shell32
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    _user32.MonitorFromWindow.restype = wt.HANDLE
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _kernel32.OpenProcess.restype = wt.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                                     ctypes.POINTER(wt.DWORD)]
else:                                   # tests on other systems
    _user32 = _kernel32 = _shell32 = None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def _process_name(hwnd) -> str:
    pid = wt.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return "pythonw.exe"            # one of our own windows
    h = _kernel32.OpenProcess(0x1000, False, pid.value)     # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wt.DWORD(len(buf))
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        _kernel32.CloseHandle(h)


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def looks_like_game(d3d_fullscreen: bool, covers_monitor: bool, has_caption: bool, exe: str) -> bool:
    """The detection rule on its own, so it can be tested without a real game."""
    if exe in NOT_GAMES:
        return False
    if d3d_fullscreen:
        return True
    return covers_monitor and not has_caption and bool(exe)


def detect_game() -> str:
    """The exe name of a full-screen game in front, or "" when there is none."""
    if _user32 is None:
        return ""
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd or _class_name(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return ""
        state = ctypes.c_int(0)
        d3d = (_shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0
               and state.value == QUNS_RUNNING_D3D_FULL_SCREEN)
        r = wt.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(r))
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if not _user32.GetMonitorInfoW(_user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
            return ""
        m = mi.rcMonitor
        covers = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
        if not (d3d or covers):
            return ""
        caption = (_user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CAPTION) == WS_CAPTION
        exe = _process_name(hwnd)
        return exe if looks_like_game(d3d, covers, caption, exe) else ""
    except Exception:
        return ""


class GameMode(QObject):
    changed = Signal(bool)

    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.active = False
        self.forced = False             # "Game Mode On Now"
        self.game = ""                  # exe of the detected game
        self._streak = 0
        self._islands: List[QObject] = []
        self._hidden: list = []         # (widget, was_visible) we hid
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(POLL_MS)

    # ── settings ─────────────────────────────────────────────────────────────

    @property
    def mode(self) -> str:
        val = self._settings.get("game_mode", "auto") if self._settings is not None else "auto"
        return val if val in ("auto", "off") else "auto"

    def set_mode(self, mode: str):
        if self._settings is not None:
            self._settings.set("game_mode", mode, save_now=True)
        if mode == "off" and self.active and not self.forced:
            self._set_active(False)

    def set_forced(self, on: bool):
        self.forced = bool(on)
        self._streak = 0
        self._set_active(self.forced or (self.mode == "auto" and bool(detect_game())))

    def register_island(self, island):
        if island is not None and island not in self._islands:
            self._islands.append(island)

    # ── detection ────────────────────────────────────────────────────────────

    def _poll(self):
        if self.forced:
            return
        game = detect_game() if self.mode == "auto" else ""
        want = bool(game)
        if want == self.active:
            self._streak = 0
            if game:
                self.game = game
            return
        self._streak += 1
        if self._streak >= CONFIRM_POLLS:
            self._streak = 0
            self.game = game
            self._set_active(want)

    # ── getting out of the way ───────────────────────────────────────────────

    def _set_active(self, on: bool):
        if on == self.active:
            return
        self.active = on
        if on:
            self._hide_everything()
        else:
            self._restore_everything()
        print(f"[game_mode] {'on' if on else 'off'}{(' · ' + self.game) if on and self.game else ''}")
        self.changed.emit(on)

    def _pets(self) -> list:
        try:
            from pet_manager import PetManager
            return list(PetManager.instance().pets)
        except Exception:
            return []

    def _all_islands(self) -> list:
        found = list(self._islands)
        for pet in self._pets():
            isl = getattr(pet, "_island", None)
            if isl is not None and isl not in found:
                found.append(isl)
        return found

    def _hide(self, w, is_pet: bool = False):
        try:
            self._hidden.append((w, w.isVisible(), is_pet))
            w._game_hidden = True          # their setVisible() refuses to show while set
            w.hide()
        except RuntimeError:               # already deleted
            pass

    def _hide_everything(self):
        self._hidden = []
        for pet in self._pets():
            try:
                pet._timer.stop()           # the animation / movement loop
                bubble = getattr(pet, "_bubble", None)
                if bubble is not None:
                    bubble.hide()
            except Exception:
                pass
            self._hide(pet, is_pet=True)
        for isl in self._all_islands():
            self._hide(isl)
        try:
            import desktop_widgets
            dw = desktop_widgets.manager()
            if dw is not None:
                for w in dw.all_widgets():
                    self._hide(w)
        except Exception:
            pass
        try:
            import live_wallpaper
            lw = live_wallpaper.manager()
            if lw is not None:
                lw.set_game_paused(True)
        except Exception:
            pass

    def _restore_everything(self):
        hidden, self._hidden = self._hidden, []
        for w, was_visible, is_pet in hidden:
            try:
                w._game_hidden = False
                if was_visible:
                    w.show()
                if is_pet:
                    w._last_frame_time = time.monotonic()      # no jump after the pause
                    w._timer.start(w.FRAME_MS)
            except (RuntimeError, AttributeError):
                pass
        try:
            import live_wallpaper
            lw = live_wallpaper.manager()
            if lw is not None:
                lw.set_game_paused(False)
        except Exception:
            pass

    # ── menu ─────────────────────────────────────────────────────────────────

    def populate_menu(self, menu):
        from PySide6.QtGui import QAction
        if self.active:
            status = QAction(f"🎮 Active{(' · ' + self.game) if self.game else ''}", menu)
            status.setEnabled(False)
            menu.addAction(status)
            menu.addSeparator()
        auto = QAction("Turn On for Full-Screen Games", menu)
        auto.setCheckable(True)
        auto.setChecked(self.mode == "auto")
        auto.toggled.connect(lambda on: self.set_mode("auto" if on else "off"))
        menu.addAction(auto)
        now = QAction("Game Mode On Now", menu)
        now.setCheckable(True)
        now.setChecked(self.forced)
        now.toggled.connect(self.set_forced)
        menu.addAction(now)
        note = QAction("Hides pets, Island and widgets; pauses the wallpaper", menu)
        note.setEnabled(False)
        menu.addAction(note)


_instance: Optional[GameMode] = None


def install(settings=None, island=None) -> Optional[GameMode]:
    global _instance
    if sys.platform != "win32":
        return None
    if _instance is None:
        from PySide6.QtWidgets import QApplication
        _instance = GameMode(settings, parent=QApplication.instance())
    _instance.register_island(island)
    return _instance


def manager() -> Optional[GameMode]:
    return _instance
