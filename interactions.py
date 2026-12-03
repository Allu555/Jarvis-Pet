"""
Pet-to-pet interactions: when two pets meet on the desktop they play a short
scripted scene together — greetings, high-fives, naps, and special scenes for
character pairs (siblings, rivals, sparring partners…).

The director is pure Python and works with any object that exposes the small
"actor" interface used below, so it can be unit-tested without Qt windows:

    pet_type: str
    is_available_for_interaction() -> bool
    interaction_position() -> (x, y, size)
    play_interaction_step(action: str, text: str, hold: float)
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class Step:
    at: float        # seconds after scene start
    who: int         # 0 = first pet, 1 = second pet
    action: str      # movement action name ("happy", "roar", …)
    text: str = ""   # speech bubble ("" = no bubble)
    hold: float = 2.5


Scene = List[Step]

# ── Scenes ────────────────────────────────────────────────────────────────────

GENERIC_SCENES: List[Scene] = [
    [  # greeting
        Step(0.0, 0, "happy", "Oh hey! 👋"),
        Step(1.4, 1, "happy", "Hiii! Fancy meeting you here ✨"),
    ],
    [  # high five
        Step(0.0, 0, "jump", "High five! ✋"),
        Step(0.3, 1, "jump", "✋ *SLAP!* 💥"),
        Step(2.0, 0, "happy", "Nice one! 😄", 2.0),
    ],
    [  # nap together
        Step(0.0, 0, "sit", "*yawn* Nap break? 😴", 3.0),
        Step(1.5, 1, "sleep", "Zzz… 💤", 6.0),
        Step(3.0, 0, "sleep", "", 5.0),
    ],
    [  # gossip
        Step(0.0, 0, "idea", "Psst… did you see what the user's typing? 👀"),
        Step(2.0, 1, "shrug", "Probably another bug fix 🤷"),
        Step(3.8, 0, "happy", "Haha! 😂", 2.0),
    ],
]

CAT_TYPES = {"drip_cat", "gamer_cat", "cyber_cat", "explorer_cat", "batman_cat"}

# (who=0 character, who=1 character, scene)
_PAIR_SCENES: List[Tuple[str, str, Scene]] = [
    ("tanjiro", "nezuko", [
        Step(0.0, 0, "happy", "Nezuko! Are you okay? 🌸"),
        Step(1.5, 1, "happy", "Mmh mmh! 🎋💖"),
        Step(3.0, 0, "sit", "Let's rest together for a bit.", 3.0),
    ]),
    ("zenitsu", "nezuko", [
        Step(0.0, 0, "happy", "N-N-Nezuko-chan!! 💛⚡"),
        Step(1.5, 1, "shrug", "Mmh? 🌸"),
        Step(3.0, 0, "cry", "She looked at me!! 😭✨"),
    ]),
    ("tanjiro", "zenitsu", [
        Step(0.0, 1, "cry", "Tanjiro, I'm gonna die out here! 😭"),
        Step(1.6, 0, "happy", "You'll be fine, Zenitsu! ⚔️"),
    ]),
    ("tanjiro", "inosuke", [
        Step(0.0, 1, "roar", "MONJIRO! FIGHT ME! 🐗"),
        Step(1.6, 0, "shrug", "It's Tanjiro… 😅"),
    ]),
    ("rengoku", "akaza", [
        Step(0.0, 1, "roar", "Become a demon, Kyojuro! ❄️"),
        Step(1.6, 0, "roar", "NEVER! Set your heart ablaze! 🔥"),
        Step(3.4, 1, "shrug", "Tch… 😤", 2.0),
    ]),
    ("spiderman", "venom", [
        Step(0.0, 1, "roar", "WE ARE VENOM! 🕷️"),
        Step(1.4, 0, "jump", "THWIP! Not today, buddy! 🕸️"),
    ]),
    ("spiderman", "ghost_spider", [
        Step(0.0, 0, "happy", "Gwen! Patrol together? 🕸️"),
        Step(1.4, 1, "happy", "Race you to the taskbar! 🌸"),
        Step(2.6, 0, "jump", "", 1.5),
        Step(2.6, 1, "jump", "", 1.5),
    ]),
    ("batman", "batman_cat", [
        Step(0.0, 0, "work", "Report, partner. 🦇"),
        Step(1.4, 1, "happy", "Meow. Gotham's quiet tonight 🐱"),
    ]),
    ("ironman", "astro_bot", [
        Step(0.0, 0, "idea", "Nice reactor, little guy 🤖"),
        Step(1.4, 1, "happy", "Beep boop! 💙✨"),
    ]),
]

SPARRERS = {"goku", "naruto", "luffy", "gojo", "rengoku", "tanjiro", "inosuke", "akaza"}

SPAR_SCENE: Scene = [
    Step(0.0, 0, "roar", "You look strong… Let's spar! 🥋"),
    Step(1.4, 1, "roar", "Bring it on! 🔥"),
    Step(2.8, 0, "jump", "", 1.5),
    Step(3.0, 1, "jump", "", 1.5),
    Step(4.4, 0, "happy", "Good fight! 🤝", 2.0),
    Step(4.6, 1, "happy", "", 2.0),
]

CAT_SCENE: Scene = [
    Step(0.0, 0, "happy", "Mrrp? 🐱"),
    Step(1.2, 1, "happy", "Mrrrow~ 🐾"),
    Step(2.6, 0, "sit", "*synchronised loaf* 🍞", 3.0),
    Step(2.8, 1, "sit", "", 3.0),
]


def pick_scene(type_a: str, type_b: str, rng: random.Random = random) -> Tuple[Scene, bool]:
    """Return (scene, swapped). If swapped, cast the pets in order (b, a)."""
    for first, second, scene in _PAIR_SCENES:
        if (type_a, type_b) == (first, second):
            return scene, False
        if (type_b, type_a) == (first, second):
            return scene, True
    if type_a in CAT_TYPES and type_b in CAT_TYPES:
        return CAT_SCENE, False
    if type_a in SPARRERS and type_b in SPARRERS and rng.random() < 0.6:
        return SPAR_SCENE, False
    return rng.choice(GENERIC_SCENES), False


def scene_length(scene: Scene) -> float:
    return max(s.at + s.hold for s in scene)


# ── Director ──────────────────────────────────────────────────────────────────

PAIR_COOLDOWN = 120.0     # same two pets won't interact again for this long
GLOBAL_COOLDOWN = 25.0    # min gap between any two scenes
MEET_CHANCE = 0.35        # chance per check that a close pair starts a scene


class InteractionDirector:
    """Finds pets that are close together and plays scenes between them.

    ``schedule(delay_seconds, fn)`` runs ``fn`` later (QTimer.singleShot in
    the app, an immediate/fake scheduler in tests).
    """

    def __init__(self, schedule: Callable[[float, Callable[[], None]], None],
                 rng: Optional[random.Random] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._schedule = schedule
        self._rng = rng or random.Random()
        self._clock = clock
        self._pair_last: dict = {}
        self._last_scene = -GLOBAL_COOLDOWN
        self._busy: dict = {}    # id(pet) -> busy-until timestamp

    def check(self, pets: Sequence) -> bool:
        """Look for a close, free pair and start a scene. Returns True if started."""
        now = self._clock()
        if now - self._last_scene < GLOBAL_COOLDOWN:
            return False
        free = [p for p in pets if self._busy.get(id(p), 0.0) <= now
                and _safe(lambda: p.is_available_for_interaction(), False)]
        for a, b in _pairs(free):
            if not _close(a, b):
                continue
            key = frozenset({id(a), id(b)})
            if now - self._pair_last.get(key, -PAIR_COOLDOWN) < PAIR_COOLDOWN:
                continue
            if self._rng.random() > MEET_CHANCE:
                continue
            self._start(a, b, now, key)
            return True
        return False

    def _start(self, a, b, now: float, key):
        scene, swapped = pick_scene(a.pet_type, b.pet_type, self._rng)
        cast = (b, a) if swapped else (a, b)
        length = scene_length(scene)
        self._last_scene = now
        self._pair_last[key] = now
        for p in cast:
            self._busy[id(p)] = now + length
        for step in scene:
            actor = cast[step.who]
            self._schedule(step.at, lambda actor=actor, step=step:
                           _safe(lambda: actor.play_interaction_step(step.action, step.text, step.hold)))


def _pairs(items: Sequence) -> Iterable:
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            yield items[i], items[j]


def _close(a, b) -> bool:
    ax, ay, asz = a.interaction_position()
    bx, by, bsz = b.interaction_position()
    size = max(asz, bsz)
    return abs(ax - bx) <= size * 1.4 and abs(ay - by) <= size * 0.6


def _safe(fn, default=None):
    """Pets can be closed mid-scene (deleted Qt object) — never crash."""
    try:
        return fn()
    except (RuntimeError, AttributeError):
        return default
