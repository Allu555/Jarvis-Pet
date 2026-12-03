"""
F1: Live Activity Framework for Origin Island.

Provides the Activity base class and ActivityManager that ranks live
activities by priority and prunes expired ones.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional


@dataclass
class Activity:
    """Base class for any live Origin Island activity (timers, deadlines, calls, etc.)."""

    id: str
    priority: int = 50
    title: str = ""
    subtitle: str = ""
    expires_at: Optional[float] = None  # monotonic timestamp, None = persistent
    on_click_cb: Optional[Callable[[], None]] = field(default=None, repr=False)

    def is_expired(self, now: Optional[float] = None) -> bool:
        if self.expires_at is None:
            return False
        t = time.monotonic() if now is None else now
        return t >= self.expires_at

    # ── Shared visual API (used by the unified Live Activity pill renderer) ──
    icon: str = ""

    def accent_rgb(self) -> tuple:
        """RGB accent colour for ring/progress."""
        return (10, 132, 255)

    def progress_value(self) -> Optional[float]:
        """0..1 progress for the ring, or None for no ring."""
        return None

    def value_text(self) -> str:
        """Short right-aligned value (e.g. '2:41', '12m')."""
        return self.subtitle

    def pulsing(self) -> bool:
        return False

    def compact_paint(self, painter, rect) -> None:
        """Override to render compact pill indicator inside ``rect``."""

    def expanded_paint(self, painter, rect) -> None:
        """Override to render expanded card content inside ``rect``."""

    def on_click(self) -> None:
        if self.on_click_cb is not None:
            self.on_click_cb()


class ActivityManager:
    """Thread-safe-ish UI-thread registry that ranks live activities by priority."""

    def __init__(self) -> None:
        self._activities: Dict[str, Activity] = {}

    def register(self, activity: Activity) -> None:
        self._activities[activity.id] = activity

    def remove(self, activity_id: str) -> Optional[Activity]:
        return self._activities.pop(activity_id, None)

    def get(self, activity_id: str) -> Optional[Activity]:
        return self._activities.get(activity_id)

    def prune(self, now: Optional[float] = None) -> int:
        t = time.monotonic() if now is None else now
        expired = [k for k, v in self._activities.items() if v.is_expired(t)]
        for k in expired:
            del self._activities[k]
        return len(expired)

    def live(self, now: Optional[float] = None) -> List[Activity]:
        t = time.monotonic() if now is None else now
        self.prune(t)
        return sorted(
            self._activities.values(),
            key=lambda a: (-a.priority, a.id),
        )

    def top(self, now: Optional[float] = None) -> Optional[Activity]:
        items = self.live(now)
        return items[0] if items else None

    def count(self, now: Optional[float] = None) -> int:
        return len(self.live(now))
