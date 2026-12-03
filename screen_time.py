"""
Screen time: which app is in front, and for how long, today.

The island samples the foreground window every few seconds while the user is
actually at the keyboard (idle time is not counted) and keeps a per-day total
for each app in ``%APPDATA%\\PixelPet\\screen_time.json`` (last 7 days).
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

KEEP_DAYS = 7
MAX_SAMPLE = 30.0          # never credit more than this per sample (sleep / hiccups)

# Friendly names for common executables
_FRIENDLY = {
    "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
    "code": "VS Code", "devenv": "Visual Studio", "pycharm64": "PyCharm", "idea64": "IntelliJ",
    "explorer": "File Explorer", "windowsterminal": "Terminal", "cmd": "Terminal",
    "powershell": "PowerShell", "pwsh": "PowerShell", "spotify": "Spotify", "discord": "Discord",
    "slack": "Slack", "teams": "Teams", "ms-teams": "Teams", "zoom": "Zoom", "winword": "Word",
    "excel": "Excel", "powerpnt": "PowerPoint", "outlook": "Outlook", "olk": "Outlook",
    "notepad": "Notepad", "obs64": "OBS", "steam": "Steam", "whatsapp": "WhatsApp",
    "telegram": "Telegram", "figma": "Figma", "notion": "Notion", "vlc": "VLC",
}
# Things that aren't really "apps" the user is using
_IGNORED = {"lockapp", "searchhost", "shellexperiencehost", "startmenuexperiencehost",
            "applicationframehost", "textinputhost", "python", "pythonw", "py"}


def friendly_app_name(exe: str) -> Optional[str]:
    base = os.path.basename(exe or "").lower()
    if base.endswith(".exe"):
        base = base[:-4]
    if not base or base in _IGNORED:
        return None
    return _FRIENDLY.get(base, base[:1].upper() + base[1:])


def foreground_app() -> Optional[str]:
    """Friendly name of the app owning the foreground window (Windows only)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return None
        import psutil
        return friendly_app_name(psutil.Process(pid.value).name())
    except Exception:
        return None


def format_duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "<1m"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


class ScreenTimeTracker:
    def __init__(self, path: Optional[Path] = None,
                 today: Callable[[], _dt.date] = _dt.date.today):
        if path is None:
            path = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "screen_time.json"
        self.path = Path(path)
        self._today = today
        self._days: Dict[str, Dict[str, float]] = {}
        self._dirty = False
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._days = {d: {a: float(s) for a, s in apps.items()}
                              for d, apps in data.items() if isinstance(apps, dict)}
        except (OSError, ValueError):
            self._days = {}

    def save(self):
        if not self._dirty:
            return
        keep = sorted(self._days)[-KEEP_DAYS:]
        self._days = {d: self._days[d] for d in keep}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._days), encoding="utf-8")
            os.replace(tmp, self.path)
            self._dirty = False
        except OSError:
            pass

    def record(self, app: Optional[str], seconds: float):
        if not app or seconds <= 0:
            return
        day = self._days.setdefault(self._today().isoformat(), {})
        day[app] = day.get(app, 0.0) + min(float(seconds), MAX_SAMPLE)
        self._dirty = True

    def today(self) -> Dict[str, float]:
        return dict(self._days.get(self._today().isoformat(), {}))

    def total_today(self) -> float:
        return sum(self.today().values())

    def top_today(self, n: int = 3) -> List[Tuple[str, float]]:
        return sorted(self.today().items(), key=lambda kv: kv[1], reverse=True)[:n]
