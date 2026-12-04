"""
Focus mode: a countdown that also turns on Do Not Disturb.

A plain session is one countdown. A Pomodoro set chains them: focus, short
break, focus, … and a long break after the last round. ``poll`` says a phase
has ended; ``advance`` then starts the next one (or ends the set).

Pure logic (no Qt) so it can be unit-tested with a fake clock. The island
drives it: it starts/stops sessions, polls for completion and uses ``active``
to hold back notification cards and keep the pets quiet.
"""

from __future__ import annotations

import datetime as _dt
import time
from typing import Callable, Optional

PRESETS = (25, 50)
POMODORO = {"work": 25, "short": 5, "long": 15, "rounds": 4}


class FocusSession:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 today: Callable[[], _dt.date] = _dt.date.today):
        self._clock = clock
        self._today = today
        self._end: Optional[float] = None
        self.duration = 0.0
        self.label = ""
        self._stats_day = today()
        self.sessions_today = 0
        self.minutes_today = 0
        self.suppressed = 0           # notifications held back this session
        self.phase = "focus"          # "focus" | "break"
        self.pomodoro = False         # running a Pomodoro set
        self.round = 0                # 1-based focus round within the set
        self.plan = dict(POMODORO)

    # ── state ────────────────────────────────────────────────────────────────

    @property
    def active(self) -> bool:
        return self._end is not None

    @property
    def in_break(self) -> bool:
        return self.active and self.phase == "break"

    @property
    def quiet(self) -> bool:
        """Do Not Disturb: only while focusing, not on a break."""
        return self.active and self.phase == "focus"

    def remaining(self) -> float:
        if self._end is None:
            return 0.0
        return max(0.0, self._end - self._clock())

    def progress(self) -> float:
        """0 → 1 through the session."""
        if self._end is None or self.duration <= 0:
            return 0.0
        return min(1.0, 1.0 - self.remaining() / self.duration)

    def remaining_text(self) -> str:
        s = int(round(self.remaining()))
        return f"{s // 60}:{s % 60:02d}"

    # ── control ──────────────────────────────────────────────────────────────

    def start(self, minutes: float, label: str = ""):
        """A single focus session (ends any Pomodoro set)."""
        self.pomodoro = False
        self.round = 0
        self._begin(minutes, "focus", label)

    def start_pomodoro(self, work: float = 25, short: float = 5, long: float = 15, rounds: int = 4):
        self.plan = {"work": work, "short": short, "long": long, "rounds": max(1, int(rounds))}
        self.pomodoro = True
        self.round = 1
        self._begin(work, "focus", "Pomodoro")

    def _begin(self, minutes: float, phase: str, label: str = ""):
        self.phase = phase
        self.duration = max(1.0, float(minutes) * 60.0)
        self._end = self._clock() + self.duration
        self.label = label
        self.suppressed = 0

    def extend(self, minutes: float = 5):
        if self._end is not None:
            self._end += minutes * 60.0
            self.duration += minutes * 60.0

    def stop(self) -> int:
        """Cancel early; returns whole minutes actually focused (not counted as a session)."""
        if self._end is None:
            return 0
        done = int((self.duration - self.remaining()) // 60) if self.phase == "focus" else 0
        self._end = None
        self.pomodoro = False
        self.phase = "focus"
        return done

    def skip(self) -> str:
        """Pomodoro: end the current phase now and start the next one."""
        if self._end is None or not self.pomodoro:
            return ""
        self._end = None
        return self.advance()

    def advance(self) -> str:
        """After a phase ends: start the next one. Returns "break", "focus" or "" (set over)."""
        if not self.pomodoro:
            return ""
        plan = self.plan
        if self.phase == "focus":
            last = self.round >= plan["rounds"]
            self._begin(plan["long"] if last else plan["short"], "break", self.label)
            return "break"
        if self.round >= plan["rounds"]:
            self.pomodoro = False
            self.phase = "focus"
            return ""
        self.round += 1
        self._begin(plan["work"], "focus", self.label)
        return "focus"

    def poll(self) -> bool:
        """True exactly once, when a running session reaches zero."""
        if self._end is None or self.remaining() > 0:
            return False
        self._end = None
        if self.phase != "focus":
            return True
        self._roll_day()
        self.sessions_today += 1
        self.minutes_today += int(round(self.duration / 60.0))
        return True

    def _roll_day(self):
        if self._today() != self._stats_day:
            self._stats_day = self._today()
            self.sessions_today = 0
            self.minutes_today = 0

    def stats_text(self) -> str:
        self._roll_day()
        if not self.sessions_today:
            return "No sessions yet today"
        s = "session" if self.sessions_today == 1 else "sessions"
        return f"{self.sessions_today} {s} · {self.minutes_today}m today"
