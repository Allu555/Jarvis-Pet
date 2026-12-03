"""
Smart context reactions — makes the pet notice what's happening on the PC.

Polls cheap Win32 APIs (no extra dependencies) every few seconds and emits
at most one rate-limited ``Reaction`` at a time:

  • Battery low (20 % / 10 %) while unplugged, and a thank-you when plugged in
  • CPU pegged above 90 % for ~30 s
  • Late-night bedtime nudges (23:00 – 04:59)
  • Stretch-break reminder after an hour of continuous activity
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import random
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class Reaction:
    anim: str          # animation / movement action name, e.g. "happy"
    message: str       # speech-bubble text
    duration: float = 4.5


# ── Win32 helpers ─────────────────────────────────────────────────────────────

class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.wintypes.DWORD),
        ("BatteryFullLifeTime", ctypes.wintypes.DWORD),
    ]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


try:
    _kernel32 = ctypes.windll.kernel32
    _user32 = ctypes.windll.user32
except AttributeError:  # non-Windows (tests / CI linting)
    _kernel32 = _user32 = None


def read_battery() -> Optional[tuple[int, bool]]:
    """(percent, plugged_in) or None when there is no battery."""
    if _kernel32 is None:
        return None
    st = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None
    if st.BatteryFlag & 128 or st.BatteryLifePercent == 255:  # no system battery
        return None
    return int(st.BatteryLifePercent), st.ACLineStatus == 1


def _filetime_to_int(ft: ctypes.wintypes.FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def read_cpu_times() -> Optional[tuple[int, int]]:
    """(idle, total) cumulative CPU ticks."""
    if _kernel32 is None:
        return None
    idle, kern, user = (ctypes.wintypes.FILETIME() for _ in range(3))
    if not _kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return None
    i = _filetime_to_int(idle)
    # Kernel time already includes idle time
    return i, _filetime_to_int(kern) + _filetime_to_int(user)


def seconds_since_last_input() -> float:
    if _user32 is None:
        return 0.0
    lii = _LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not _user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick = _kernel32.GetTickCount() & 0xFFFFFFFF
    return ((tick - lii.dwTime) & 0xFFFFFFFF) / 1000.0


# ── Monitor ───────────────────────────────────────────────────────────────────

POLL_SECONDS = 10.0
GLOBAL_COOLDOWN = 45.0           # min gap between any two reactions
CPU_HOT_PERCENT = 90.0
CPU_HOT_POLLS = 3                # consecutive hot polls (~30 s) before reacting
CPU_COOLDOWN = 15 * 60.0
LATE_NIGHT_COOLDOWN = 60 * 60.0
BREAK_AFTER = 60 * 60.0          # continuous activity before a stretch nudge
BREAK_RESET_IDLE = 5 * 60.0      # this much idle time counts as a break


class ReactionMonitor:
    def __init__(self):
        self._next_poll = time.monotonic() + POLL_SECONDS
        self._last_reaction = 0.0
        # battery
        self._last_plugged: Optional[bool] = None
        self._warned_levels: set[int] = set()
        # cpu
        self._prev_cpu = read_cpu_times()
        self._hot_polls = 0
        self._last_cpu_warn = -CPU_COOLDOWN
        # late night
        self._last_night_nudge = -LATE_NIGHT_COOLDOWN
        # breaks
        self._active_since = time.monotonic()

    def poll(self, now: Optional[float] = None) -> Optional[Reaction]:
        """Call often (every tick is fine); does real work every POLL_SECONDS."""
        now = time.monotonic() if now is None else now
        if now < self._next_poll:
            return None
        self._next_poll = now + POLL_SECONDS

        # Always update trackers, even during cooldown, so state stays accurate
        candidates = [
            self._check_battery(),
            self._check_cpu(now),
            self._check_breaks(now),
            self._check_late_night(now),
        ]
        if now - self._last_reaction < GLOBAL_COOLDOWN:
            return None
        for r in candidates:
            if r is not None:
                self._last_reaction = now
                return r
        return None

    # ── individual checks ────────────────────────────────────────────────────

    def _check_battery(self) -> Optional[Reaction]:
        info = read_battery()
        if info is None:
            return None
        pct, plugged = info
        prev = self._last_plugged
        self._last_plugged = plugged

        if plugged:
            self._warned_levels.clear()
            if prev is False:
                return Reaction("happy", f"Ahh, charging! ⚡ Thanks!\nBattery at {pct}%.", 3.5)
            return None

        for level in (10, 20):
            if pct <= level and level not in self._warned_levels:
                # Mark this and every higher level as warned
                self._warned_levels.update(l for l in (10, 20) if l >= level)
                if level == 10:
                    return Reaction("cry", f"Battery at {pct}%! 🪫\nPlease plug me in before I faint…", 5.0)
                return Reaction("sad", f"Battery's getting low ({pct}%) 🔋\nMaybe find a charger?", 4.5)
        return None

    def _check_cpu(self, now: float) -> Optional[Reaction]:
        cur = read_cpu_times()
        prev, self._prev_cpu = self._prev_cpu, cur
        if cur is None or prev is None:
            return None
        d_total = cur[1] - prev[1]
        if d_total <= 0:
            return None
        usage = 100.0 * (1.0 - (cur[0] - prev[0]) / d_total)
        self._hot_polls = self._hot_polls + 1 if usage >= CPU_HOT_PERCENT else 0
        if self._hot_polls >= CPU_HOT_POLLS and now - self._last_cpu_warn > CPU_COOLDOWN:
            self._last_cpu_warn = now
            self._hot_polls = 0
            return Reaction("shrug", f"Phew, CPU at {usage:.0f}%! 🔥\nSomething's working really hard…", 4.5)
        return None

    def _check_breaks(self, now: float) -> Optional[Reaction]:
        if seconds_since_last_input() >= BREAK_RESET_IDLE:
            self._active_since = now
            return None
        if now - self._active_since >= BREAK_AFTER:
            self._active_since = now
            return Reaction("idea", random.choice([
                "You've been at it for an hour! 🧘\nStretch break? I'll guard the desktop.",
                "One hour straight! 💧\nGrab some water and rest your eyes.",
                "Break time! 👀 Look at something 20 ft away for 20 seconds.",
            ]), 5.5)
        return None

    def _check_late_night(self, now: float) -> Optional[Reaction]:
        t = datetime.now()
        if not (t.hour >= 23 or t.hour < 5):
            return None
        if now - self._last_night_nudge < LATE_NIGHT_COOLDOWN:
            return None
        if seconds_since_last_input() > 120:  # nobody's here
            return None
        self._last_night_nudge = now
        clock = t.strftime("%I:%M %p").lstrip("0")
        return Reaction("sleep", f"*yawn* It's {clock}… 🌙\nDon't stay up too late, okay?", 4.5)
