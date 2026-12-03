"""
Pet care & progression — a gentle Tamagotchi layer.

Each character has three needs (0–100) and XP:

  🍖 fullness   drops ~10/h; feed to refill
  ⚡ energy     drops ~6/h while awake; recovers fast while the pet sleeps
  💖 happiness  drops ~8/h; play, pats and throws raise it

XP comes from keeping the user company (active minutes) and from care.
Pets never die and never drop to zero while the app is closed — they
"wait for you" (offline decay stops at OFFLINE_FLOOR, energy refills).

Stats advance by wall-clock time since the last update, so several windows
showing the same character can all call ``advance()`` without double-counting.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

FULLNESS_DECAY_H = 10.0
HAPPINESS_DECAY_H = 8.0
ENERGY_DECAY_H = 6.0
ENERGY_SLEEP_GAIN_H = 45.0
XP_PER_ACTIVE_MIN = 2.0
OFFLINE_FLOOR = 35.0
NAG_COOLDOWN = 30 * 60.0
AWAY_GAP = 5 * 60.0             # longer gaps (app closed, PC asleep) use offline rules

SNACKS = {
    "apple": ("🍎 Apple", 25, 4),     # (label, fullness, happiness)
    "onigiri": ("🍙 Rice ball", 40, 6),
    "cake": ("🍰 Cake (treat)", 15, 18),
}


def level_for_xp(xp: float) -> int:
    return 1 + int(math.sqrt(max(0.0, xp) / 20.0))


def xp_for_level(level: int) -> float:
    return 20.0 * (level - 1) ** 2


@dataclass
class CareStats:
    fullness: float = 80.0
    energy: float = 80.0
    happiness: float = 80.0
    xp: float = 0.0
    last: float = field(default_factory=time.time)
    last_nag: Dict[str, float] = field(default_factory=dict)
    last_pat_xp: float = 0.0
    last_fun: float = 0.0

    # ── derived ──────────────────────────────────────────────────────────────

    @property
    def level(self) -> int:
        return level_for_xp(self.xp)

    def level_progress(self) -> float:
        lo, hi = xp_for_level(self.level), xp_for_level(self.level + 1)
        return (self.xp - lo) / (hi - lo) if hi > lo else 0.0

    def mood(self) -> str:
        if self.fullness < 25:
            return "hungry"
        if self.energy < 20:
            return "tired"
        if self.happiness < 30:
            return "sad"
        if min(self.fullness, self.energy, self.happiness) >= 70:
            return "happy"
        return "ok"

    def status_line(self) -> str:
        mood_emoji = {"hungry": "🍖", "tired": "😴", "sad": "🥺", "happy": "😄", "ok": "🙂"}[self.mood()]
        return (f"Lv {self.level} {mood_emoji}   🍖 {self.fullness:.0f}%   "
                f"⚡ {self.energy:.0f}%   💖 {self.happiness:.0f}%")

    # ── time ─────────────────────────────────────────────────────────────────

    def apply_offline(self, now: float):
        """Catch up after the app was closed: gentle, never punishing."""
        gap = now - self.last
        if gap <= AWAY_GAP:
            return
        hours = gap / 3600.0
        self.fullness = max(min(self.fullness, OFFLINE_FLOOR), self.fullness - FULLNESS_DECAY_H * hours)
        self.happiness = max(min(self.happiness, OFFLINE_FLOOR), self.happiness - HAPPINESS_DECAY_H * hours)
        self.energy = 100.0        # slept while you were away
        self.last = now

    def advance(self, now: float, sleeping: bool, user_active: bool) -> List[str]:
        """Advance needs to ``now``. Returns events: 'level_up', 'nag:<need>'."""
        dt = now - self.last
        if dt < 1.0:
            return []
        if dt > AWAY_GAP:          # PC was asleep / app suspended
            self.apply_offline(now)
            return []
        self.last = now
        hours = dt / 3600.0
        before = self.level

        self.fullness = _clamp(self.fullness - FULLNESS_DECAY_H * hours)
        self.happiness = _clamp(self.happiness - HAPPINESS_DECAY_H * hours)
        if sleeping:
            self.energy = _clamp(self.energy + ENERGY_SLEEP_GAIN_H * hours)
        else:
            self.energy = _clamp(self.energy - ENERGY_DECAY_H * hours)
        if user_active:
            self.xp += XP_PER_ACTIVE_MIN * dt / 60.0

        events = []
        if self.level > before:
            events.append("level_up")
        for need, value, limit in (("hungry", self.fullness, 25),
                                   ("tired", self.energy, 20),
                                   ("sad", self.happiness, 30)):
            last_nag = self.last_nag.get(need)
            if value < limit and (last_nag is None or now - last_nag >= NAG_COOLDOWN):
                self.last_nag[need] = now
                events.append(f"nag:{need}")
                break   # one nag at a time
        return events

    # ── care actions: return (message, animation, events) ───────────────────

    def feed(self, snack: str, now: float) -> Tuple[str, str, List[str]]:
        label, full, happy = SNACKS.get(snack, SNACKS["apple"])
        emoji = label.split()[0]
        if self.fullness >= 95:
            return f"I'm stuffed! Maybe later {emoji}", "shrug", []
        before = self.level
        self.fullness = _clamp(self.fullness + full)
        self.happiness = _clamp(self.happiness + happy)
        self.xp += 5
        msg = {"apple": "Crunch crunch! 🍎 Thank you!",
               "onigiri": "Mmm, onigiri! 🍙 So filling!",
               "cake": "CAKE!! 🍰✨ Best day ever!"}.get(snack, f"Yum! {emoji}")
        return msg, "happy", self._level_events(before)

    def play(self, now: float) -> Tuple[str, str, List[str]]:
        if self.energy < 15:
            return "Too sleepy to play… 😴 Can I nap first?", "sit", []
        if self.fullness < 10:
            return "Too hungry to play… 🍖", "sad", []
        before = self.level
        self.happiness = _clamp(self.happiness + 20)
        self.energy = _clamp(self.energy - 10)
        self.fullness = _clamp(self.fullness - 4)
        self.xp += 8
        return "Wheee! Play time! 🎾✨", "jump", self._level_events(before)

    def pat(self, now: float) -> List[str]:
        before = self.level
        self.happiness = _clamp(self.happiness + 3)
        if now - self.last_pat_xp >= 20.0:
            self.last_pat_xp = now
            self.xp += 1
        return self._level_events(before)

    def fun(self, now: float, ouch: bool = False) -> List[str]:
        """Thrown around: fun, unless it was a hard slam."""
        if ouch:
            self.happiness = _clamp(self.happiness - 3)
            return []
        before = self.level
        self.happiness = _clamp(self.happiness + 5)
        if now - self.last_fun >= 30.0:
            self.last_fun = now
            self.xp += 3
        return self._level_events(before)

    def reward(self, xp: float, happiness: float = 0.0) -> List[str]:
        """Bonus for something the user achieved (focus session, finished to-do)."""
        before = self.level
        self.xp += max(0.0, xp)
        self.happiness = _clamp(self.happiness + happiness)
        return self._level_events(before)

    def _level_events(self, before: int) -> List[str]:
        return ["level_up"] if self.level > before else []


NAG_MESSAGES = {
    "hungry": "My tummy's rumbling… 🍖\n(Right-click me → Care → Feed)",
    "tired": "So… sleepy… 😴\n(Right-click me → Care → Nap)",
    "sad": "I'm feeling a bit lonely… 🥺\nPlay with me? (Right-click → Care)",
}


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


class CareStore:
    """Shared, persisted stats per pet character."""

    def __init__(self, path: Optional[Path] = None):
        if path is None:
            base = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet"
            path = base / "pet_care.json"
        self.path = Path(path)
        self._pets: Dict[str, CareStats] = {}
        self._load()

    def maybe_save(self, every: float = 60.0):
        now = time.monotonic()
        if now - getattr(self, "_last_save", 0.0) >= every:
            self._last_save = now
            self.save()

    def get(self, pet_type: str) -> CareStats:
        if pet_type not in self._pets:
            self._pets[pet_type] = CareStats()
        return self._pets[pet_type]

    def _load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        now = time.time()
        known = set(CareStats.__dataclass_fields__)
        for pet_type, data in raw.items():
            if not isinstance(data, dict):
                continue
            stats = CareStats(**{k: v for k, v in data.items() if k in known})
            stats.apply_offline(now)
            self._pets[pet_type] = stats

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({k: asdict(v) for k, v in self._pets.items()}, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


_store: Optional[CareStore] = None


def care_store() -> CareStore:
    global _store
    if _store is None:
        _store = CareStore()
    return _store
