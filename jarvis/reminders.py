"""
reminders.py – Reminders and routines that survive restarts.

  • Reminders: "remind me to call mum tomorrow at 5pm", "remind me every
    weekday at 9 to stand up", "remind me in 20 minutes to check the oven".
    Stored in %APPDATA%\\PixelPet\\reminders.json; a missed reminder (PC off)
    still fires once when JARVIS starts again.
  • Routines: named lists of spoken commands ("morning" → weather, to-do
    list, reminders) that run on request or on a schedule.
    Stored in %APPDATA%\\PixelPet\\routines.json.

Pure logic: no audio, no Qt. ``Scheduler`` polls both stores on a thread and
calls back into JARVIS.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

REPEATS = ("hourly", "daily", "weekdays", "weekly")
DEFAULT_HOUR = 9
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_NUMS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
         "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50}
_PARTS_OF_DAY = {"morning": 9, "afternoon": 14, "evening": 18, "night": 20, "tonight": 20}


def data_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "PixelPet"


# ─── Time parsing ─────────────────────────────────────────────────────────────

_NUM_RE = r"(\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty five|forty|fifty)"
_CLOCK_RE = r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?"


def _num(tok: str) -> int:
    return int(tok) if tok.isdigit() else _NUMS.get(tok, 1)


def _clock(h: int, m: int, ampm: Optional[str]) -> Tuple[int, int, bool]:
    """(hour, minute, explicit) – explicit = am/pm given or 24h clock used."""
    if ampm:
        pm = ampm.startswith("p")
        h = h % 12 + (12 if pm else 0)
        return h, m, True
    return h, m, h > 12 or h == 0


def _next_at(now: _dt.datetime, h: int, m: int, explicit: bool,
             day: Optional[_dt.date] = None) -> _dt.datetime:
    """Soonest future time at h:m (an ambiguous '5' means 5am or 5pm, whichever is next)."""
    if day is not None:
        base = _dt.datetime.combine(day, _dt.time())
        cand = base.replace(hour=h % 24, minute=m)
        if not explicit and h < 12 and h != 0 and cand.hour < 7:
            cand += _dt.timedelta(hours=12)      # "tomorrow at 5" → 5pm, not 5am
        return cand
    today = now.replace(second=0, microsecond=0)
    options = [today.replace(hour=h % 24, minute=m)]
    if not explicit and 1 <= h <= 11:
        options.append(today.replace(hour=h + 12, minute=m))
    for c in sorted(options):
        if c > now:
            return c
    return min(options) + _dt.timedelta(days=1)


def parse_reminder(text: str, now: Optional[_dt.datetime] = None
                   ) -> Tuple[str, Optional[_dt.datetime], Optional[str]]:
    """Split 'call mum tomorrow at 5pm' into ('call mum', <datetime>, None).

    Returns (message, due, repeat); due is None when no time was found.
    """
    now = now or _dt.datetime.now()
    s = " " + " ".join(text.lower().replace(",", " ").split()) + " "
    due: Optional[_dt.datetime] = None
    repeat: Optional[str] = None
    spans: List[Tuple[int, int]] = []

    def take(m):
        spans.append(m.span())

    clock = None
    m = re.search(r"\s(?:at|@|by)\s+" + _CLOCK_RE + r"(?=\s)", s) or re.search(r"\s" + r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?=\s)", s)
    if m:
        h, mi, explicit = _clock(int(m.group(1)), int(m.group(2) or 0), m.group(3))
        if h < 24 and mi < 60:
            clock = (h, mi, explicit)
            take(m)
    if clock is None:
        m = re.search(r"\s(?:at\s+)?(noon|midday|midnight)(?=\s)", s)
        if m:
            clock = (12, 0, True) if m.group(1) in ("noon", "midday") else (0, 0, True)
            take(m)
    if clock is None:
        m = re.search(r"\s(?:at|for|before|around)\s+(breakfast|lunch|dinner)(?:\s*time)?(?=\s)", s) \
            or re.search(r"\s(breakfast|lunch|dinner)\s*time(?=\s)", s)
        if m:
            clock = {"breakfast": (8, 0, True), "lunch": (12, 30, True), "dinner": (19, 0, True)}[m.group(1)]
            take(m)

    # every …
    m = re.search(r"\severy\s+(hour|day|morning|evening|night|weekday|week\s*day|"
                  + "|".join(_WEEKDAYS) + r")(?=\s)", s)
    if m:
        take(m)
        what = m.group(1).replace(" ", "")
        if what == "hour":
            repeat, due = "hourly", now.replace(second=0, microsecond=0) + _dt.timedelta(hours=1)
        else:
            h, mi, ex = clock or (_PARTS_OF_DAY.get(what, DEFAULT_HOUR), 0, True)
            if not ex:          # a routine "at 9" means 9am; "at 5" means 5pm
                h, ex = (h + 12 if 1 <= h <= 6 else h), True
            if what in _WEEKDAYS:
                repeat = "weekly"
                wd = _WEEKDAYS.index(what)
                days = (wd - now.weekday()) % 7
                due = _next_at(now, h, mi, ex, day=(now + _dt.timedelta(days=days)).date())
                if due <= now:
                    due += _dt.timedelta(days=7)
            else:
                repeat = "weekdays" if what == "weekday" else "daily"
                due = _next_at(now, h, mi, ex)
                while repeat == "weekdays" and due.weekday() >= 5:
                    due += _dt.timedelta(days=1)
    else:
        # in N units / in half an hour
        m = re.search(r"\s(?:in|after)\s+(?:half\s+an?\s+hour|" + _NUM_RE
                      + r"\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?))(?:\s+and\s+a\s+half)?(?=\s)", s)
        if m:
            take(m)
            if "half" in m.group(0) and m.group(1) is None:
                delta = _dt.timedelta(minutes=30)
            else:
                n, unit = _num(m.group(1)), m.group(2)
                per = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit[0]]
                secs = n * per + (per // 2 if m.group(0).rstrip().endswith("half") else 0)
                delta = _dt.timedelta(seconds=secs)
            due = now + delta
        else:
            day: Optional[_dt.date] = None
            part = None
            m = re.search(r"\s(tomorrow|tmrw|today|tonight)(?:\s+(morning|afternoon|evening|night))?(?=\s)", s)
            if m:
                take(m)
                word = m.group(1)
                day = (now + _dt.timedelta(days=1)).date() if word in ("tomorrow", "tmrw") else now.date()
                part = "night" if word == "tonight" else m.group(2)
            else:
                m = re.search(r"\s(?:on\s+|next\s+|this\s+)?(" + "|".join(_WEEKDAYS) + r")(?:\s+(morning|afternoon|evening|night))?(?=\s)", s)
                if m:
                    take(m)
                    wd = _WEEKDAYS.index(m.group(1))
                    days = (wd - now.weekday()) % 7 or 7
                    day = (now + _dt.timedelta(days=days)).date()
                    part = m.group(2)
                else:
                    m = re.search(r"\sthis\s+(morning|afternoon|evening)(?=\s)", s)
                    if m:
                        take(m)
                        day, part = now.date(), m.group(1)
            if day is not None:
                if clock:
                    due = _next_at(now, *clock, day=day)
                else:
                    due = _dt.datetime.combine(day, _dt.time(_PARTS_OF_DAY.get(part or "", DEFAULT_HOUR)))
                if due <= now and day == now.date():
                    due += _dt.timedelta(days=1)
            elif clock:
                due = _next_at(now, *clock)

    # message = text minus the time phrases
    msg = s
    for a, b in sorted(spans, reverse=True):
        msg = msg[:a] + " " + msg[b:]
    msg = " ".join(msg.split())
    msg = re.sub(r"^(?:me\s+)?(?:to|that|about|of)\s+", "", msg)
    msg = re.sub(r"\s+(?:to|that|about)$", "", msg).strip(" .!?")
    return msg, due, repeat


def next_occurrence(due: _dt.datetime, repeat: str, after: _dt.datetime) -> _dt.datetime:
    step = {"hourly": _dt.timedelta(hours=1), "daily": _dt.timedelta(days=1),
            "weekdays": _dt.timedelta(days=1), "weekly": _dt.timedelta(days=7)}[repeat]
    nxt = due
    for _ in range(100000):
        nxt += step
        if repeat == "weekdays" and nxt.weekday() >= 5:
            continue
        if nxt > after:
            return nxt
    return after + step


def describe_due(due: _dt.datetime, now: Optional[_dt.datetime] = None) -> str:
    now = now or _dt.datetime.now()
    clock = due.strftime("%I:%M %p").lstrip("0")
    days = (due.date() - now.date()).days
    if days == 0:
        mins = int((due - now).total_seconds() // 60)
        if mins < 60:
            return f"in {max(1, mins)} minute{'s' if mins != 1 else ''}"
        return f"today at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if days < 7:
        return f"{due.strftime('%A')} at {clock}"
    return due.strftime("%d %B at ") + clock


def describe_repeat(repeat: Optional[str], due: _dt.datetime) -> str:
    clock = due.strftime("%I:%M %p").lstrip("0")
    return {"hourly": "every hour", "daily": f"every day at {clock}",
            "weekdays": f"every weekday at {clock}",
            "weekly": f"every {due.strftime('%A')} at {clock}"}.get(repeat or "", "")


# ─── Stores ───────────────────────────────────────────────────────────────────

def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


class ReminderStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else data_dir() / "reminders.json"
        self._lock = threading.Lock()
        self._items: List[Dict] = self._load()

    def _load(self) -> List[Dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in data.get("reminders", []) if r.get("message") and r.get("due")]
        except (OSError, ValueError, AttributeError):
            return []

    def _save(self):
        _atomic_write(self.path, {"reminders": self._items})

    def add(self, message: str, due: _dt.datetime, repeat: Optional[str] = None) -> Dict:
        item = {"id": uuid.uuid4().hex[:8], "message": message.strip()[:200],
                "due": due.timestamp(), "repeat": repeat if repeat in REPEATS else None}
        with self._lock:
            self._items.append(item)
            self._save()
        return item

    def upcoming(self, limit: int = 10) -> List[Dict]:
        with self._lock:
            return sorted(self._items, key=lambda r: r["due"])[:limit]

    def cancel(self, query: str) -> Optional[Dict]:
        q = " ".join(query.lower().split())
        with self._lock:
            for pred in (lambda t: t == q, lambda t: q in t, lambda t: t in q and t):
                for r in sorted(self._items, key=lambda r: r["due"]):
                    if q and pred(r["message"].lower()):
                        self._items.remove(r)
                        self._save()
                        return r
        return None

    def pop_due(self, now: Optional[_dt.datetime] = None) -> List[Dict]:
        """Reminders that are due; repeating ones are rescheduled, others removed."""
        now = now or _dt.datetime.now()
        ts = now.timestamp()
        fired: List[Dict] = []
        with self._lock:
            for r in list(self._items):
                if r["due"] > ts:
                    continue
                late = ts - r["due"] > 120
                fired.append(dict(r, late=late))
                if r.get("repeat"):
                    r["due"] = next_occurrence(_dt.datetime.fromtimestamp(r["due"]), r["repeat"], now).timestamp()
                else:
                    self._items.remove(r)
            if fired:
                self._save()
        return fired


DEFAULT_ROUTINES = {
    "morning": {"steps": ["what's the weather", "what's on my to-do list", "what are my reminders"],
                "at": None, "days": None},
}


class RoutineStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else data_dir() / "routines.json"
        self._lock = threading.Lock()
        self._routines: Dict[str, Dict] = self._load()

    def _load(self) -> Dict[str, Dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {k.lower(): v for k, v in data.items() if isinstance(v, dict) and v.get("steps")}
        except (OSError, ValueError):
            pass
        return json.loads(json.dumps(DEFAULT_ROUTINES))

    def _save(self):
        _atomic_write(self.path, self._routines)

    def names(self) -> List[str]:
        return sorted(self._routines)

    def get(self, name: str) -> Optional[Dict]:
        key = " ".join(name.lower().replace("routine", "").split())
        return self._routines.get(key)

    def save_routine(self, name: str, steps: List[str], at: Optional[str] = None,
                     days: Optional[str] = None) -> Dict:
        key = " ".join(name.lower().replace("routine", "").split())
        if at and not re.fullmatch(r"\d{1,2}:\d{2}", at):
            at = None
        r = {"steps": [s.strip() for s in steps if s and s.strip()][:12], "at": at,
             "days": days if days in ("daily", "weekdays", "weekends") else ("daily" if at else None)}
        with self._lock:
            self._routines[key] = r
            self._save()
        return r

    def delete(self, name: str) -> bool:
        key = " ".join(name.lower().replace("routine", "").split())
        with self._lock:
            if key in self._routines:
                del self._routines[key]
                self._save()
                return True
        return False

    def due(self, now: Optional[_dt.datetime] = None) -> List[str]:
        """Scheduled routines whose time has come today (each runs once a day)."""
        now = now or _dt.datetime.now()
        today = now.date().isoformat()
        out = []
        with self._lock:
            for name, r in self._routines.items():
                at, days = r.get("at"), r.get("days") or "daily"
                if not at or r.get("last_run") == today:
                    continue
                if days == "weekdays" and now.weekday() >= 5 or days == "weekends" and now.weekday() < 5:
                    continue
                h, m = (int(x) for x in at.split(":"))
                start = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if start <= now < start + _dt.timedelta(minutes=30):    # don't run hours late
                    r["last_run"] = today
                    out.append(name)
            if out:
                self._save()
        return out


# ─── Scheduler ────────────────────────────────────────────────────────────────

class Scheduler:
    """Polls reminders and routines; calls back on the scheduler thread."""

    def __init__(self, reminders: ReminderStore, routines: RoutineStore,
                 on_reminder: Callable[[Dict], None], on_routine: Callable[[str], None],
                 interval: float = 10.0):
        self.reminders, self.routines = reminders, routines
        self.on_reminder, self.on_routine = on_reminder, on_routine
        self.interval = interval
        self._stop = threading.Event()

    def tick(self, now: Optional[_dt.datetime] = None):
        for r in self.reminders.pop_due(now):
            self.on_reminder(r)
        for name in self.routines.due(now):
            self.on_routine(name)

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:
                time.sleep(1)

    def start(self):
        threading.Thread(target=self._run, name="jarvis-scheduler", daemon=True).start()

    def stop(self):
        self._stop.set()


_reminders: Optional[ReminderStore] = None
_routines: Optional[RoutineStore] = None


def reminder_store() -> ReminderStore:
    global _reminders
    if _reminders is None:
        _reminders = ReminderStore()
    return _reminders


def routine_store() -> RoutineStore:
    global _routines
    if _routines is None:
        _routines = RoutineStore()
    return _routines
