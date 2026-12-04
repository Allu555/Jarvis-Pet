"""
Follows File Explorer copies, moves and deletes so the Island can show them.

Explorer shows its progress window (class ``OperationStatusWindow``) for any
transfer that takes more than a moment, and keeps its title up to date:
"41% complete". Reading that title once a second is all we need: no hooks,
no shell extensions. A window without a percentage (still "Calculating…",
or asking about a file conflict) keeps the last known value.

When the window closes we can't tell finished from cancelled, so we guess
from the progress and speed so far: if it would have reached ~100% by now,
it finished.
"""

from __future__ import annotations

import ctypes
import re
import sys
import time
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

WINDOW_CLASS = "OperationStatusWindow"
_PCT = re.compile(r"(\d{1,3})\s*%")


@dataclass
class CopyOp:
    hwnd: int
    started: float
    percent: Optional[int] = None
    title: str = ""
    samples: List[Tuple[float, int]] = field(default_factory=list)   # (time, percent)

    def rate(self) -> float:
        """Percent per second over the last ~10 s (0 when unknown)."""
        if len(self.samples) < 2:
            return 0.0
        (t0, p0), (t1, p1) = self.samples[0], self.samples[-1]
        return max(0.0, (p1 - p0) / (t1 - t0)) if t1 > t0 else 0.0

    def seconds_left(self) -> Optional[float]:
        r = self.rate()
        if self.percent is None or r <= 0:
            return None
        return (100 - self.percent) / r


@dataclass
class CopyEvent:
    kind: str            # "started" | "completed" | "cancelled"
    op: CopyOp


def _list_windows() -> List[Tuple[int, str]]:
    """(hwnd, title) of every visible Explorer progress window."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    found: List[Tuple[int, str]] = []
    buf = ctypes.create_unicode_buffer(256)

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lp):
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value == WINDOW_CLASS and user32.IsWindowVisible(hwnd):
            user32.GetWindowTextW(hwnd, buf, 256)
            found.append((int(hwnd), buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return found


def parse_percent(title: str) -> Optional[int]:
    m = _PCT.search(title or "")
    if not m:
        return None
    return max(0, min(100, int(m.group(1))))


class CopyTracker:
    def __init__(self, lister: Callable[[], List[Tuple[int, str]]] = _list_windows,
                 clock: Callable[[], float] = time.monotonic):
        self._lister = lister
        self._clock = clock
        self.active: Dict[int, CopyOp] = {}

    def poll(self) -> List[CopyEvent]:
        now = self._clock()
        events: List[CopyEvent] = []
        seen = set()
        for hwnd, title in self._lister():
            pct = parse_percent(title)
            op = self.active.get(hwnd)
            if op is None:
                if pct is None:              # "Progress" / "Calculating…": not started yet
                    continue
                op = CopyOp(hwnd=hwnd, started=now)
                self.active[hwnd] = op
                events.append(CopyEvent("started", op))
            seen.add(hwnd)
            op.title = title
            if pct is not None:
                op.percent = pct
                op.samples.append((now, pct))
                op.samples = [s for s in op.samples if now - s[0] <= 10.0]
        for hwnd in [h for h in self.active if h not in seen]:
            op = self.active.pop(hwnd)
            events.append(CopyEvent("completed" if self._probably_done(op, now) else "cancelled", op))
        return events

    @staticmethod
    def _probably_done(op: CopyOp, now: float) -> bool:
        if op.percent is None:
            return False
        if op.percent >= 95:
            return True
        last_t = op.samples[-1][0] if op.samples else now
        return op.percent + op.rate() * (now - last_t + 1.0) >= 97


def bring_to_front(hwnd: int):
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
