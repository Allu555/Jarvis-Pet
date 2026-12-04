"""
Phase 1 Quick Wins for Origin Island (M1):
  • #3  Multiple named timers (parse_duration, TimerItem, TimerManager, TimerActivity)
  • #6  Exam/deadline countdown (DeadlineItem, DeadlineManager, urgency colors)
  • #7  Network monitor (60-point latency sparkline + Wi-Fi drop check)
  • #18 Mic/camera privacy dots (Windows ConsentStore registry watcher)
  • #24 Auto-hide in fullscreen (foreground window rect check)
  • WidgetsMixin for OriginIsland (keeps origin_island.py lean)
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import socket
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

import math
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication

from island_activities import Activity, ActivityManager
from island_events import island_bus
from island_fetch import shared_fetch

APP_DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet"
TIMERS_FILE = APP_DATA_DIR / "timers.json"
DEADLINES_FILE = APP_DATA_DIR / "deadlines.json"


# ── #3 Multiple Named Timers ─────────────────────────────────────────────────

_DUR_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)\b", re.I)


def parse_duration(text: str) -> Optional[Tuple[str, float]]:
    """Parse phrases like 'Tea 3m', 'Study 1h 30m', '45s' -> (label, seconds)."""
    if not text or not text.strip():
        return None
    matches = list(_DUR_TOKEN_RE.finditer(text))
    if not matches:
        return None
    total_sec = 0.0
    for m in matches:
        val = float(m.group(1))
        unit = m.group(2).lower()[0]
        if unit == "h":
            total_sec += val * 3600.0
        elif unit == "m":
            total_sec += val * 60.0
        else:
            total_sec += val
    if total_sec <= 0:
        return None
    # Label = text with duration tokens removed
    label = _DUR_TOKEN_RE.sub("", text).strip(" :-,\t")
    return (label or "Timer", total_sec)


def format_timer_remaining(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


@dataclass
class TimerItem:
    id: str
    label: str
    duration_sec: float
    end_epoch: float  # wall-clock unix timestamp so timers survive restarts

    def remaining(self, now_epoch: Optional[float] = None) -> float:
        t = time.time() if now_epoch is None else now_epoch
        return max(0.0, self.end_epoch - t)

    def progress(self, now_epoch: Optional[float] = None) -> float:
        if self.duration_sec <= 0:
            return 1.0
        rem = self.remaining(now_epoch)
        return max(0.0, min(1.0, 1.0 - rem / self.duration_sec))

    def is_done(self, now_epoch: Optional[float] = None) -> bool:
        return self.remaining(now_epoch) <= 0.0


class TimerActivity(Activity):
    """Live Island Activity representing an active countdown timer."""

    def __init__(self, timer_item: TimerItem) -> None:
        super().__init__(
            id=f"timer:{timer_item.id}",
            priority=85,
            title=timer_item.label,
            subtitle=format_timer_remaining(timer_item.remaining()),
        )
        self.timer_item = timer_item

    icon = "timer"

    def accent_rgb(self) -> tuple:
        rem = self.timer_item.remaining()
        return (255, 69, 58) if rem < 10 else (255, 159, 10)

    def progress_value(self) -> Optional[float]:
        return 1.0 - self.timer_item.progress()

    def value_text(self) -> str:
        return format_timer_remaining(self.timer_item.remaining())

    def pulsing(self) -> bool:
        return self.timer_item.remaining() < 10


class TimerManager:
    """Manages multiple named countdown timers with JSON persistence."""

    def __init__(self, path: Path = TIMERS_FILE) -> None:
        self._path = path
        self.timers: List[TimerItem] = []
        self._seq = 0
        self.load()

    def add(self, label: str, duration_sec: float, now_epoch: Optional[float] = None) -> TimerItem:
        t = time.time() if now_epoch is None else now_epoch
        self._seq += 1
        item = TimerItem(
            id=f"{int(t)}_{self._seq}",
            label=label.strip() or "Timer",
            duration_sec=float(duration_sec),
            end_epoch=t + float(duration_sec),
        )
        self.timers.append(item)
        self.save()
        return item

    def add_from_text(self, text: str, now_epoch: Optional[float] = None) -> Optional[TimerItem]:
        parsed = parse_duration(text)
        if parsed is None:
            return None
        label, secs = parsed
        return self.add(label, secs, now_epoch=now_epoch)

    def remove(self, timer_id: str) -> bool:
        before = len(self.timers)
        self.timers = [t for t in self.timers if t.id != timer_id]
        if len(self.timers) != before:
            self.save()
            return True
        return False

    def pop_finished(self, now_epoch: Optional[float] = None) -> List[TimerItem]:
        t = time.time() if now_epoch is None else now_epoch
        done = [x for x in self.timers if x.is_done(t)]
        if done:
            self.timers = [x for x in self.timers if not x.is_done(t)]
            self.save()
        return done

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = [
                {"id": x.id, "label": x.label, "duration_sec": x.duration_sec, "end_epoch": x.end_epoch}
                for x in self.timers
            ]
            self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def load(self) -> None:
        try:
            if not self._path.exists():
                return
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            now = time.time()
            self.timers = [
                TimerItem(
                    id=str(d["id"]),
                    label=str(d.get("label", "Timer")),
                    duration_sec=float(d.get("duration_sec", 60.0)),
                    end_epoch=float(d["end_epoch"]),
                )
                for d in raw
                if float(d.get("end_epoch", 0)) > now
            ]
        except Exception:
            self.timers = []


# ── #6 Exam / Deadline Countdown ─────────────────────────────────────────────

def deadline_urgency(remaining_sec: float) -> str:
    """Return urgency bucket: 'green' | 'amber' (<3d) | 'red' (<24h) | 'pulsing' (<1h)."""
    if remaining_sec < 3600:
        return "pulsing"
    if remaining_sec < 86400:
        return "red"
    if remaining_sec < 3 * 86400:
        return "amber"
    return "green"


def urgency_qcolor(bucket: str) -> QColor:
    return {
        "green": QColor(52, 199, 89),
        "amber": QColor(255, 175, 64),
        "red": QColor(255, 69, 58),
        "pulsing": QColor(255, 55, 95),
    }.get(bucket, QColor(52, 199, 89))


def format_countdown(remaining_sec: float) -> str:
    if remaining_sec <= 0:
        return "Due!"
    mins = int(remaining_sec // 60)
    hours, mins = divmod(mins, 60)
    days, hours = divmod(hours, 24)
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{max(1, mins)}m"


@dataclass
class DeadlineItem:
    title: str
    due_epoch: float

    def remaining(self, now_epoch: Optional[float] = None) -> float:
        t = time.time() if now_epoch is None else now_epoch
        return max(0.0, self.due_epoch - t)


class DeadlineManager:
    """Loads upcoming deadlines from deadlines.json."""

    def __init__(self, path: Path = DEADLINES_FILE) -> None:
        self._path = path
        self.items: List[DeadlineItem] = []
        self.load()

    def load(self, now_epoch: Optional[float] = None) -> None:
        now = time.time() if now_epoch is None else now_epoch
        if not self._path.exists():
            self.items = []
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            loaded: List[DeadlineItem] = []
            for entry in raw:
                title = str(entry.get("title", "Deadline"))
                if "due_epoch" in entry:
                    due = float(entry["due_epoch"])
                elif "due" in entry:
                    due = datetime.fromisoformat(str(entry["due"])).timestamp()
                else:
                    continue
                if due > now:
                    loaded.append(DeadlineItem(title=title, due_epoch=due))
            loaded.sort(key=lambda d: d.due_epoch)
            self.items = loaded
        except Exception:
            self.items = []

    def next_deadline(self, now_epoch: Optional[float] = None) -> Optional[DeadlineItem]:
        t = time.time() if now_epoch is None else now_epoch
        upcoming = [d for d in self.items if d.due_epoch > t]
        return min(upcoming, key=lambda d: d.due_epoch) if upcoming else None


class DeadlineActivity(Activity):
    """Live Activity for the next deadline once it is within 3 days."""

    icon = "deadline"

    def __init__(self, item: DeadlineItem) -> None:
        super().__init__(id="deadline:next", priority=60, title=item.title)
        self.item = item

    def accent_rgb(self) -> tuple:
        c = urgency_qcolor(deadline_urgency(self.item.remaining()))
        return (c.red(), c.green(), c.blue())

    def progress_value(self) -> Optional[float]:
        # Ring drains across the final 3 days.
        return max(0.0, min(1.0, self.item.remaining() / (3 * 86400.0)))

    def value_text(self) -> str:
        return format_countdown(self.item.remaining())

    def pulsing(self) -> bool:
        return deadline_urgency(self.item.remaining()) == "pulsing"


# ── #7 Network Monitor (Ping + Sparkline + Wi-Fi drop) ───────────────────────

def measure_tcp_latency_ms(host: str = "1.1.1.1", port: int = 443, timeout: float = 1.5) -> Optional[float]:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (time.monotonic() - t0) * 1000.0
    except OSError:
        return None


class NetworkMonitorService:
    """Tracks up to 60 ping latency samples and detects offline drops."""

    def __init__(self, maxlen: int = 60) -> None:
        self.history: Deque[Optional[float]] = deque(maxlen=maxlen)
        self.last_latency_ms: Optional[float] = None
        self.online: bool = True

    def record(self, latency_ms: Optional[float]) -> bool:
        """Record a sample; returns True if connection just dropped."""
        was_online = self.online
        self.history.append(latency_ms)
        self.last_latency_ms = latency_ms
        self.online = latency_ms is not None
        return was_online and not self.online

    def poll_async(self) -> None:
        def _on_done(ms: Optional[float]) -> None:
            was_online = self.online
            dropped = self.record(ms)
            if dropped:
                island_bus().emit("network_dropped", "offline")
            elif not was_online and self.online:
                island_bus().emit("network_restored", f"{int(ms or 0)} ms")

        shared_fetch().fetch_async(
            "netmon:ping",
            measure_tcp_latency_ms,
            ttl_seconds=4.0,
            on_done=_on_done,
            force=True,
        )


# ── #18 Mic / Camera Privacy Dots (Windows Registry) ─────────────────────────

def _query_consent_active(device: str) -> List[str]:
    """Return list of app names currently using 'microphone' or 'webcam'."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    base = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\{device}"
    active: List[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                sub_path = f"{base}\\{sub_name}"
                if sub_name == "NonPackaged":
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub_path) as np_key:
                        j = 0
                        while True:
                            try:
                                np_name = winreg.EnumKey(np_key, j)
                                j += 1
                            except OSError:
                                break
                            if _is_consent_key_active(winreg, f"{sub_path}\\{np_name}"):
                                active.append(np_name.split("#")[-1])
                else:
                    if _is_consent_key_active(winreg, sub_path):
                        active.append(sub_name.split("_")[0])
    except OSError:
        pass
    return active


def _is_consent_key_active(winreg_mod, path: str) -> bool:
    try:
        with winreg_mod.OpenKey(winreg_mod.HKEY_CURRENT_USER, path) as k:
            start, _ = winreg_mod.QueryValueEx(k, "LastUsedTimeStart")
            stop, _ = winreg_mod.QueryValueEx(k, "LastUsedTimeStop")
            return int(start) > 0 and int(stop) == 0
    except OSError:
        return False


class PrivacyWatcher:
    """Polls Windows mic/webcam ConsentStore keys."""

    def __init__(self) -> None:
        self.mic_apps: List[str] = []
        self.cam_apps: List[str] = []

    def poll(self) -> Tuple[List[str], List[str]]:
        self.mic_apps = _query_consent_active("microphone")
        self.cam_apps = _query_consent_active("webcam")
        return self.mic_apps, self.cam_apps


# ── #24 Auto-hide in Fullscreen ──────────────────────────────────────────────

_IGNORE_FULLSCREEN_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
}


def is_foreground_fullscreen(screen_w: int, screen_h: int) -> bool:
    """True when a non-shell, non-self foreground window covers the full monitor."""
    if os.name != "nt" or screen_w <= 0 or screen_h <= 0:
        return False
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            return False
        cls_buf = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in _IGNORE_FULLSCREEN_CLASSES:
            return False
        rect = wt.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        return (rect.right - rect.left) >= screen_w - 2 and (rect.bottom - rect.top) >= screen_h - 2
    except Exception:
        return False


# ── OriginIsland Mixin ───────────────────────────────────────────────────────

class WidgetsMixin:
    """Mixed into OriginIsland to host F1 ActivityManager & Phase 1 widgets."""

    def _init_widgets(self) -> None:
        self.activity_manager = ActivityManager()
        self.timer_manager = TimerManager()
        self.deadline_manager = DeadlineManager()
        self.netmon = NetworkMonitorService()
        self.privacy_watcher = PrivacyWatcher()
        self._fullscreen_hidden = False
        self._activity_swap_offset = 0

        # Network drop alert arrives through the event bus from the fetch worker.
        island_bus().event.connect(self._on_widget_bus_event)

        self._widget_timer = QTimer(self)
        self._widget_timer.setInterval(1000)
        self._widget_timer.timeout.connect(self._tick_widgets)
        self._widget_timer.start()
        self._widget_tick_count = 0

    def _widget_cfg(self, name: str, key: str = "enabled", default=True):
        settings = getattr(self, "_settings", None)
        if not settings:
            return default
        try:
            widgets = settings.get("island_widgets", {}) or {}
        except Exception:
            return default
        section = widgets.get(name, {}) or {}
        return section.get(key, default)

    def start_named_timer(self, text: str) -> Optional[TimerItem]:
        item = self.timer_manager.add_from_text(text)
        if item is not None:
            self.activity_manager.register(TimerActivity(item))
            self.update()
        return item

    def _widget_notify(self, app: str, title: str, body: str) -> None:
        if hasattr(self, "show_notification"):
            try:
                self.show_notification(app, title, body, force=True)
            except Exception:
                pass

    def _on_widget_bus_event(self, kind: str, text: str) -> None:
        if kind == "network_dropped":
            self._widget_notify("Network", "Connection lost", "Wi-Fi or internet dropped")
        elif kind == "network_restored":
            self._widget_notify("Network", "Back online", text or "Connection restored")

    def _tick_widgets(self) -> None:
        self._widget_tick_count += 1
        n = self._widget_tick_count

        # #3 Named timers
        if self._widget_cfg("timers", "enabled", True):
            for done in self.timer_manager.pop_finished():
                self.activity_manager.remove(f"timer:{done.id}")
                island_bus().emit("timer_done", done.label)
                self._widget_notify("Timer", f"{done.label} is done", "Time's up!")
                try:
                    QApplication.beep()
                except Exception:
                    pass
            for t in self.timer_manager.timers:
                if self.activity_manager.get(f"timer:{t.id}") is None:
                    self.activity_manager.register(TimerActivity(t))

        # #6 Deadlines: reload file every minute, surface within 3 days
        if self._widget_cfg("deadlines", "enabled", True):
            refresh = int(self._widget_cfg("deadlines", "refresh_sec", 60) or 60)
            if n % max(5, refresh) == 1:
                self.deadline_manager.load()
            nxt = self.deadline_manager.next_deadline()
            if nxt is not None and nxt.remaining() < 3 * 86400:
                cur = self.activity_manager.get("deadline:next")
                if cur is None or getattr(cur, "item", None) is not nxt:
                    self.activity_manager.register(DeadlineActivity(nxt))
            else:
                self.activity_manager.remove("deadline:next")
        else:
            self.activity_manager.remove("deadline:next")

        # #18 Privacy dots
        if n % 2 == 0 and self._widget_cfg("privacy_dots", "enabled", True):
            self.privacy_watcher.poll()

        # #7 Network monitor
        if self._widget_cfg("network_monitor", "enabled", False):
            every = int(self._widget_cfg("network_monitor", "refresh_sec", 5) or 5)
            if n % max(2, every) == 0:
                self.netmon.poll_async()

        # #24 Auto-hide in fullscreen
        if self._widget_cfg("fullscreen_autohide", "enabled", True):
            self._check_fullscreen_autohide()

        # #16 Screenshot card (every 3s)
        if n % 3 == 0 and hasattr(self, "_poll_screenshot_card"):
            self._poll_screenshot_card()

        # M5 feeds (lazy; each one off by default)
        if hasattr(self, "_tick_feeds"):
            self._tick_feeds(n)

        self.activity_manager.prune()
        if hasattr(self, "_tick_visuals"):
            self._tick_visuals()
        if self.activity_manager.count() > 0 or self.privacy_watcher.mic_apps or self.privacy_watcher.cam_apps:
            self.update()

    def _check_fullscreen_autohide(self) -> None:
        if getattr(self, "_game_hidden", False):        # game mode owns visibility now
            return
        screen = self.screen()
        if not screen:
            return
        geo = screen.geometry()
        dpr = screen.devicePixelRatio() or 1.0
        fs = is_foreground_fullscreen(int(geo.width() * dpr), int(geo.height() * dpr))
        cursor_at_top = QCursor.pos().y() <= geo.y() + 4
        if fs and not cursor_at_top:
            if self.isVisible() and not self._fullscreen_hidden:
                self._fullscreen_hidden = True
                self.hide()
        elif self._fullscreen_hidden:
            self._fullscreen_hidden = False
            self.show()

    # ── Live Activity pill (unified look for timers, deadlines, calls, ETAs) ──

    def _current_live_activity(self) -> Optional[Activity]:
        live = self.activity_manager.live()
        if not live:
            return None
        return live[self._activity_swap_offset % len(live)]

    def cycle_live_activity(self) -> bool:
        """Click on the compact pill rotates through live activities."""
        if self.activity_manager.count() > 1:
            self._activity_swap_offset += 1
            self.update()
            return True
        return False

    def _has_live_activity(self) -> bool:
        return hasattr(self, "activity_manager") and self.activity_manager.count() > 0

    def _paint_live_activity_compact(self, p: QPainter, theme: dict, w: int, h: int) -> bool:
        act = self._current_live_activity()
        if act is None:
            return False
        r, g, b = act.accent_rgb()
        accent = QColor(r, g, b)
        t = time.monotonic()
        pulse = (0.5 + 0.5 * math.sin(t * 6.0)) if act.pulsing() else 1.0

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = h / 2.0
        ring = max(12.0, min(20.0, h - 16.0))
        rx = 16.0
        ring_rect = QRectF(rx, cy - ring / 2.0, ring, ring)

        # Soft accent halo behind the ring
        halo = QColor(accent)
        halo.setAlpha(int(55 * pulse))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(ring_rect.adjusted(-3, -3, 3, 3))

        prog = act.progress_value()
        track = QColor(accent)
        track.setAlpha(60)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(track, 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawEllipse(ring_rect)
        if prog is not None:
            arc = QColor(accent)
            arc.setAlpha(int(255 * (0.55 + 0.45 * pulse)))
            pen = QPen(arc, 2.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(ring_rect, 90 * 16, int(360 * 16 * max(0.0, min(1.0, prog))))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawEllipse(ring_rect.center(), ring * 0.22, ring * 0.22)

        # Value on the right (tabular, accent coloured)
        value = act.value_text() or ""
        vfont = QFont("Segoe UI", 9, QFont.Weight.Bold)
        vfont.setStyleHint(QFont.StyleHint.Monospace)
        p.setFont(vfont)
        fm = QFontMetrics(vfont)
        vw = fm.horizontalAdvance(value) + 2
        right = float(w) - 16.0
        count = self.activity_manager.count()
        if count > 1:
            badge = f"+{count - 1}"
            bfont = QFont("Segoe UI", 7, QFont.Weight.Bold)
            bw = QFontMetrics(bfont).horizontalAdvance(badge) + 10
            brect = QRectF(right - bw, cy - 7, bw, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(brect, 7, 7)
            p.setFont(bfont)
            p.setPen(QColor(255, 255, 255, 200))
            p.drawText(brect, Qt.AlignmentFlag.AlignCenter, badge)
            right -= bw + 6
            p.setFont(vfont)
        p.setPen(accent)
        p.drawText(QRectF(right - vw, 0, vw, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value)

        # Title in the middle, elided
        tx = rx + ring + 9.0
        tw = max(10.0, right - vw - 8.0 - tx)
        tfont = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        p.setFont(tfont)
        text_col = QColor(theme.get("text_primary", QColor(255, 255, 255))) if isinstance(theme, dict) else QColor(255, 255, 255)
        p.setPen(text_col)
        title = QFontMetrics(tfont).elidedText(act.title or "", Qt.TextElideMode.ElideRight, int(tw))
        p.drawText(QRectF(tx, 0, tw, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        p.restore()
        return True

    def _paint_net_sparkline(self, p: QPainter, rect: QRectF, color: QColor) -> None:
        """Faint 60-point latency sparkline (#7); gaps mark offline samples."""
        samples = list(self.netmon.history) if hasattr(self, "netmon") else []
        vals = [s for s in samples if s is not None]
        if len(samples) < 2 or not vals:
            return
        hi = max(40.0, max(vals))
        step = rect.width() / max(1, len(samples) - 1)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor(color)
        col.setAlpha(70)
        p.setPen(QPen(col, 1.2))
        prev = None
        for i, s in enumerate(samples):
            if s is None:
                prev = None
                continue
            pt = QPointF(rect.left() + i * step, rect.bottom() - (s / hi) * rect.height())
            if prev is not None:
                p.drawLine(prev, pt)
            prev = pt
        p.restore()

    def _paint_compact_widgets(self, painter: QPainter, w: int, h: int) -> None:
        """Privacy dots (#18) at the pill's right edge, with a soft glow."""
        dots: List[QColor] = []
        if self.privacy_watcher.mic_apps:
            dots.append(QColor(255, 149, 0))
        if self.privacy_watcher.cam_apps:
            dots.append(QColor(48, 209, 88))
        if not dots:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        cx = float(w) - 9.0
        cy = 9.0
        for col in dots:
            glow = QColor(col)
            glow.setAlpha(70)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(cx, cy), 2.6, 2.6)
            cx -= 9.0
        painter.restore()

    def privacy_tooltip(self) -> str:
        parts = []
        if self.privacy_watcher.mic_apps:
            parts.append("Mic: " + ", ".join(self.privacy_watcher.mic_apps[:3]))
        if self.privacy_watcher.cam_apps:
            parts.append("Camera: " + ", ".join(self.privacy_watcher.cam_apps[:3]))
        return "\n".join(parts)
