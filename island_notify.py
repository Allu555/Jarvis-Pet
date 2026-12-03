"""
Phase 3 & 6 Notifications, Calls, Delivery ETA & Live Voice Waveform (M4):
  • #13 Smart notification stack (group by app, swipe/dismiss, clipboard reply)
  • #14 Incoming call card (Phone Link / HFP detection + accept/decline)
  • #5  Delivery / ride ETA tracking (regex parser + manual 'Pizza 25m' + Activity)
  • #26 Live voice waveform (mic RMS blue while listening, TTS RMS accent while speaking)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from island_activities import Activity
from island_events import island_bus


# ── #13 Smart Notification Stack ─────────────────────────────────────────────

@dataclass
class NotifItem:
    id: str
    app_name: str
    title: str
    body: str
    timestamp: float = field(default_factory=time.time)


class NotificationStack:
    """Groups incoming notifications by app name with dismiss & count helpers."""

    def __init__(self, max_per_app: int = 10) -> None:
        self._max = max_per_app
        self.groups: Dict[str, List[NotifItem]] = {}

    def push(self, item: NotifItem) -> None:
        bucket = self.groups.setdefault(item.app_name or "System", [])
        bucket.insert(0, item)
        if len(bucket) > self._max:
            del bucket[self._max:]

    def dismiss_app(self, app_name: str) -> int:
        removed = self.groups.pop(app_name, [])
        return len(removed)

    def dismiss_one(self, notif_id: str) -> bool:
        for app, items in list(self.groups.items()):
            for i, it in enumerate(items):
                if it.id == notif_id:
                    items.pop(i)
                    if not items:
                        del self.groups[app]
                    return True
        return False

    def total_count(self) -> int:
        return sum(len(v) for v in self.groups.values())

    def summary(self) -> List[Tuple[str, int, NotifItem]]:
        out = [(app, len(items), items[0]) for app, items in self.groups.items() if items]
        out.sort(key=lambda x: -x[2].timestamp)
        return out


# ── #14 Incoming Call Card ───────────────────────────────────────────────────

_CALL_RE = re.compile(r"\b(incoming call|calling\.\.\.|ringing)\b", re.I)


def detect_call_notification(app_name: str, title: str, body: str) -> Optional[str]:
    """Return caller label if notification looks like an incoming call, else None."""
    combined = f"{app_name} {title} {body}"
    if _CALL_RE.search(combined) or ("phone link" in app_name.lower() and "call" in combined.lower()):
        return (title or body or "Incoming Call").strip()
    return None


class CallActivity(Activity):
    """High-priority Live Activity for an active/incoming call."""

    def __init__(self, caller: str) -> None:
        # Ringing lasts ~45s; never leave a stale call card stuck in the pill.
        super().__init__(id="call:active", priority=100, title=caller, subtitle="Incoming",
                         expires_at=time.monotonic() + 45.0)

    icon = "call"

    def accent_rgb(self) -> tuple:
        return (48, 209, 88)

    def value_text(self) -> str:
        return "Calling"

    def pulsing(self) -> bool:
        return True


# ── #5 Delivery / Ride ETA Tracker ───────────────────────────────────────────

_ETA_RE = re.compile(r"(?:arriving|reaching|eta|in)\s+(?:in\s+)?(\d{1,3})\s*(min|mins|minutes|m)\b", re.I)
_DELIVERY_BRANDS = ("swiggy", "zomato", "uber", "ola", "rapido", "blinkit", "zepto", "amazon", "flipkart", "delivery")


def parse_delivery_eta(title: str, body: str = "") -> Optional[Tuple[str, int]]:
    """Extract (label, eta_minutes) from a notification or manual text like 'Pizza 25m'."""
    text = f"{title} {body}".strip()
    m = _ETA_RE.search(text)
    if not m:
        # Also support manual shorthand "Pizza 25m"
        m2 = re.match(r"^(.+?)\s+(\d{1,3})\s*(m|min|mins)\b", text, re.I)
        if not m2:
            return None
        return m2.group(1).strip(), max(1, int(m2.group(2)))
    mins = max(1, int(m.group(1)))
    label = (title or "Delivery").strip()[:28]
    return label, mins


class DeliveryActivity(Activity):
    """Live Activity tracking a delivery/ride countdown."""

    def __init__(self, delivery_id: str, label: str, eta_minutes: int, start_epoch: Optional[float] = None) -> None:
        now_ep = time.time() if start_epoch is None else start_epoch
        self.start_epoch = now_ep
        self.end_epoch = now_ep + eta_minutes * 60.0
        super().__init__(
            id=f"delivery:{delivery_id}",
            priority=75,
            title=label,
            subtitle=f"{eta_minutes}m",
            expires_at=time.monotonic() + eta_minutes * 60.0,
        )

    def progress(self, now_epoch: Optional[float] = None) -> float:
        t = time.time() if now_epoch is None else now_epoch
        total = max(1.0, self.end_epoch - self.start_epoch)
        return max(0.0, min(1.0, (t - self.start_epoch) / total))

    def remaining_minutes(self, now_epoch: Optional[float] = None) -> int:
        t = time.time() if now_epoch is None else now_epoch
        return max(0, int(round((self.end_epoch - t) / 60.0)))

    icon = "delivery"

    def accent_rgb(self) -> tuple:
        return (100, 210, 255)

    def progress_value(self) -> Optional[float]:
        return self.progress()

    def value_text(self) -> str:
        m = self.remaining_minutes()
        return f"{m}m" if m > 0 else "Arriving"


# ── #26 Live Voice Waveform State ────────────────────────────────────────────

class VoiceWaveformState:
    """Tracks JARVIS mic/TTS RMS levels for Island waveform rendering."""

    LISTEN_COLOR = QColor(70, 165, 255)

    def __init__(self) -> None:
        self.mode: str = "idle"  # 'idle' | 'listening' | 'speaking'
        self.rms: float = 0.0
        self.updated_at: float = 0.0

    def set_level(self, mode: str, rms: float, now: Optional[float] = None) -> None:
        self.mode = mode if mode in ("idle", "listening", "speaking") else "idle"
        self.rms = max(0.0, min(1.0, float(rms)))
        self.updated_at = time.monotonic() if now is None else now

    def is_active(self, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        return self.mode != "idle" and (t - self.updated_at) < 1.5


# ── OriginIsland Mixin ───────────────────────────────────────────────────────

class NotifyMixin:
    """Mixed into OriginIsland for M4 (#5, #13, #14, #26)."""

    def _init_notify(self) -> None:
        self.notif_stack = NotificationStack()
        self.voice_wave = VoiceWaveformState()
        self._delivery_seq = 0

    def ingest_notification(self, notif_id: str, app_name: str, title: str, body: str) -> None:
        """Route incoming Windows/app notification into stack, call card, or delivery ETA."""
        self.notif_stack.push(NotifItem(id=notif_id, app_name=app_name, title=title, body=body))

        caller = detect_call_notification(app_name, title, body)
        if caller and hasattr(self, "activity_manager"):
            self.activity_manager.register(CallActivity(caller))
            self.update()
            return

        lower = f"{app_name} {title} {body}".lower()
        if any(b in lower for b in _DELIVERY_BRANDS):
            eta = parse_delivery_eta(title, body)
            if eta and hasattr(self, "activity_manager"):
                self._delivery_seq += 1
                lbl, mins = eta
                self.activity_manager.register(DeliveryActivity(str(self._delivery_seq), lbl, mins))
                self.update()

    def add_manual_delivery(self, text: str) -> Optional[DeliveryActivity]:
        eta = parse_delivery_eta(text)
        if not eta:
            return None
        self._delivery_seq += 1
        lbl, mins = eta
        act = DeliveryActivity(str(self._delivery_seq), lbl, mins)
        if hasattr(self, "activity_manager"):
            self.activity_manager.register(act)
            self.update()
        return act

    def on_jarvis_voice_rms(self, mode: str, rms: float) -> None:
        self.voice_wave.set_level(mode, rms)
        if hasattr(self, "_visualizer"):
            self._visualizer.update_peaks([rms * (0.6 + 0.4 * ((i % 3) / 2.0)) for i in range(8)])
        self.update()
