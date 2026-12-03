"""
Focus mode: a countdown that also turns on Do Not Disturb.

Pure logic (no Qt) so it can be unit-tested with a fake clock. The island
drives it: it starts/stops sessions, polls for completion and uses ``active``
to hold back notification cards and keep the pets quiet.
"""

from __future__ import annotations

import datetime as _dt
import time
from typing import Callable, Optional

PRESETS = (25, 50)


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

    # ── state ────────────────────────────────────────────────────────────────

    @property
    def active(self) -> bool:
        return self._end is not None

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
        done = int((self.duration - self.remaining()) // 60)
        self._end = None
        return done

    def poll(self) -> bool:
        """True exactly once, when a running session reaches zero."""
        if self._end is None or self.remaining() > 0:
            return False
        self._end = None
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
