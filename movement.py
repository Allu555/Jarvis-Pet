import math
import random
import time
from collections import deque
from enum import Enum, auto
from typing import Callable, Optional
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication


class PetState(Enum):
    IDLE       = auto()
    WALK_LEFT  = auto()
    WALK_RIGHT = auto()
    SIT        = auto()
    SLEEP      = auto()
    WAKING     = auto()
    BLINKING   = auto()
    HAPPY      = auto()
    IDEA       = auto()
    WORK       = auto()
    CRY        = auto()
    SAD        = auto()
    SHRUG      = auto()
    ROARING    = auto()
    JUMPING    = auto()
    DRAG       = auto()
    FALL       = auto()
    LAND       = auto()
    MUSIC      = auto()


# Backward compatibility alias
LionState = PetState


# How long (seconds) the pet stays in each state before reconsidering
STATE_DURATION = {
    PetState.IDLE:       (1.5,  4.5),
    PetState.WALK_LEFT:  (2.0,  5.0),
    PetState.WALK_RIGHT: (2.0,  5.0),
    PetState.SIT:        (3.0,  6.0),
    PetState.SLEEP:      (8.0, 20.0),
    PetState.WAKING:     (1.5,  1.5),
    PetState.BLINKING:   (0.5,  0.5),
    PetState.HAPPY:      (2.5,  3.5),
    PetState.IDEA:       (2.5,  3.5),
    PetState.WORK:       (3.0,  4.5),
    PetState.CRY:        (2.5,  3.5),
    PetState.SAD:        (2.5,  3.5),
    PetState.SHRUG:      (2.0,  3.0),
    PetState.ROARING:    (2.5,  4.0),
    PetState.JUMPING:    (1.5,  2.5),
    PetState.DRAG:       (9999.0, 9999.0),
    PetState.FALL:       (9999.0, 9999.0),
    PetState.LAND:       (0.4,  0.4),
    PetState.MUSIC:      (3.5,  6.0),
}

# Probability weights for autonomous transitions from IDLE
IDLE_TRANSITIONS = {
    PetState.WALK_LEFT:  20,
    PetState.WALK_RIGHT: 20,
    PetState.SIT:        12,
    PetState.BLINKING:   10,
    PetState.IDEA:       10,
    PetState.WORK:       10,
    PetState.SHRUG:       8,
    PetState.HAPPY:       5,
    PetState.JUMPING:     5,
    PetState.IDLE:        5,
}

PIXELS_PER_SECOND = 110  # walking speed (pixels / sec)
PET_SIZE = 80
INACTIVITY_SLEEP = 25.0  # seconds of no user interaction before pet naps
GRAVITY = 1500.0         # gravity acceleration for realistic cute fall
FLOOR_MARGIN = 40        # gap kept between pet and bottom of its screen

# ── Throw physics tuning ──────────────────────────────────────────────────────
THROW_MIN_SPEED   = 300.0   # px/s release speed that counts as a throw
THROW_MAX_SPEED   = 4200.0  # clamp so a wild flick can't teleport the pet
WALL_RESTITUTION  = 0.65    # energy kept when bouncing off a side wall
FLOOR_RESTITUTION = 0.42    # energy kept when bouncing off the floor
BOUNCE_MIN_VY     = 380.0   # below this impact speed the pet stops bouncing
AIR_DRAG          = 0.35    # horizontal velocity lost per second in the air
GROUND_FRICTION   = 0.80    # horizontal velocity kept per floor bounce
DIZZY_IMPACT      = 1500.0  # impact speed that makes the pet dizzy

# ── Window perching ───────────────────────────────────────────────────────────
SURFACE_SINK    = 0.06    # fraction of pet height that overlaps the ledge (feet)
HOP_CHANCE      = 0.30    # chance an idle/walking pet hops onto a window
HOP_CHANCE_PERCHED = 0.08 # chance a perched pet hops to another window
HOP_MAX_HEIGHT  = 1100.0  # px (allows reaching high windows from taskbar)
HOP_MAX_DIST    = 900.0   # px horizontally
HOP_OVERSHOOT   = 60.0    # apex this far above the target ledge
WALK_OFF_CHANCE = 0.3     # at a ledge end: chance to step off instead of turning
CLIMB_REACH     = 160.0   # "Climb" walks over until the ledge is this close, then hops
CLIMB_GIVE_UP   = 25.0    # seconds to reach a window before giving up


@dataclass
class MovementController:
    walk_speed: float = PIXELS_PER_SECOND
    inactivity_sleep: float = INACTIVITY_SLEEP
    follow_cursor: bool = True
    # Returns window ledges (objects with hwnd/win_left/top/left/right); None = off
    surface_provider: Optional[Callable[[], list]] = None

    _state: PetState = field(default=PetState.IDLE, init=False)
    _x: float = field(default=0.0, init=False)
    _y: float = field(default=0.0, init=False)
    _vy: float = field(default=0.0, init=False)
    _vx: float = field(default=0.0, init=False)
    _drag_samples: deque = field(default_factory=lambda: deque(maxlen=8), init=False)
    _was_thrown: bool = field(default=False, init=False)
    _bounces: int = field(default=0, init=False)
    _peak_impact: float = field(default=0.0, init=False)
    _landing_event: Optional[dict] = field(default=None, init=False)
    _perch: Optional[object] = field(default=None, init=False)
    _hopping: bool = field(default=False, init=False)
    _climb_target: Optional[tuple] = field(default=None, init=False)
    _last_pet_size: int = field(default=PET_SIZE, init=False)
    _state_until: float = field(default=0.0, init=False)
    _last_user_action: float = field(default_factory=time.monotonic, init=False)
    _screen_width: int = field(default=1920, init=False)
    _screen_height: int = field(default=1080, init=False)
    _last_cursor_pos: tuple[int, int] = field(default=(0, 0), init=False)
    _is_dragging: bool = field(default=False, init=False)

    def __post_init__(self):
        self._screen_width, self._screen_height = self._get_screen_dimensions()
        self._x = float(random.randint(100, max(100, self._screen_width - 200)))
        self._y = float(self._screen_height - PET_SIZE - FLOOR_MARGIN)
        self._schedule_next(PetState.IDLE)

    # ── public API ────────────────────────────────────────────────────────────

    @property
    def x(self) -> int:
        return int(self._x)

    @property
    def y(self) -> int:
        return int(self._y)

    @property
    def state(self) -> PetState:
        return self._state

    @property
    def is_perched(self) -> bool:
        return self._perch is not None

    def set_position(self, x: float, y: float, pet_size: int = PET_SIZE):
        self._perch = None
        self._x, self._y = self._clamp_to_desktop(float(x), float(y), pet_size)

    def start_drag(self, x: float, y: float):
        self._is_dragging = True
        self._perch = None
        self._hopping = False
        self._climb_target = None
        self._x = x
        self._y = y
        self._vx = 0.0
        self._vy = 0.0
        self._drag_samples.clear()
        self._drag_samples.append((time.monotonic(), float(x), float(y)))
        self._last_user_action = time.monotonic()
        self._transition(PetState.DRAG)

    def drag_to(self, x: float, y: float, pet_size: int = PET_SIZE):
        self._x, self._y = self._clamp_to_desktop(float(x), float(y), pet_size)
        self._drag_samples.append((time.monotonic(), self._x, self._y))
        self._last_user_action = time.monotonic()

    def end_drag(self, pet_size: int = PET_SIZE):
        self._is_dragging = False
        now = time.monotonic()
        self._last_user_action = now
        vx, vy = self._release_velocity(now)
        speed = math.hypot(vx, vy)
        _, _, floor_y = self._bounds_at(self._x, self._y, pet_size)

        self._bounces = 0
        self._peak_impact = 0.0
        if speed >= THROW_MIN_SPEED:
            # Flicked! Launch into a ballistic arc with the hand's velocity.
            scale = min(1.0, THROW_MAX_SPEED / speed)
            self._vx, self._vy = vx * scale, vy * scale
            self._was_thrown = True
            self._transition(PetState.FALL)
        elif self._y < floor_y - 20:
            # Gently released up high: plain gravity drop.
            self._vx, self._vy = 0.0, 120.0
            self._was_thrown = False
            self._transition(PetState.FALL)
        else:
            self._vx = self._vy = 0.0
            self._was_thrown = False
            self._transition(PetState.LAND)
            self._state_until = now + 0.35

    def pop_landing_event(self) -> Optional[dict]:
        """Return (once) details of the last completed fall/throw, if any.

        Keys: ``thrown`` (bool), ``impact`` (peak floor impact speed, px/s),
        ``bounces`` (int), ``dizzy`` (bool).
        """
        ev, self._landing_event = self._landing_event, None
        return ev

    def trigger_happy(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.HAPPY)

    def trigger_idea(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.IDEA)

    def trigger_work(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.WORK)

    def trigger_cry(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.CRY)

    def trigger_sad(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.SAD)

    def trigger_shrug(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.SHRUG)

    def trigger_jump(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.JUMPING)

    def trigger_sit(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.SIT)

    def trigger_sleep(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.SLEEP)

    def trigger_roar(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.ROARING)

    def trigger_music(self):
        self._last_user_action = time.monotonic()
        self._transition(PetState.MUSIC)

    def trigger_action(self, action_name: str):
        self._last_user_action = time.monotonic()
        mapping = {
            "idle": PetState.IDLE,
            "walk_left": PetState.WALK_LEFT,
            "walk_right": PetState.WALK_RIGHT,
            "sit": PetState.SIT,
            "sleep": PetState.SLEEP,
            "wake": PetState.WAKING,
            "blink": PetState.BLINKING,
            "happy": PetState.HAPPY,
            "idea": PetState.IDEA,
            "work": PetState.WORK,
            "cry": PetState.CRY,
            "sad": PetState.SAD,
            "shrug": PetState.SHRUG,
            "jump": PetState.JUMPING,
            "roar": PetState.ROARING,
            "drag": PetState.DRAG,
            "fall": PetState.FALL,
            "land": PetState.LAND,
            "music": PetState.MUSIC,
        }
        if action_name in mapping:
            self._transition(mapping[action_name])

    def hold_action(self, action_name: str, seconds: float):
        """Play an action and keep it for ``seconds`` (e.g. while JARVIS talks)."""
        if self._state in (PetState.DRAG, PetState.FALL):
            return
        self.trigger_action(action_name)
        self._state_until = time.monotonic() + max(0.3, seconds)

    def pause(self):
        self._transition(PetState.IDLE)
        self._state_until = time.monotonic() + 9999.0

    def resume(self):
        self._state_until = time.monotonic()

    def update(self, delta: float, cursor_x: Optional[int] = None, cursor_y: Optional[int] = None, pet_size: int = PET_SIZE):
        now = time.monotonic()
        self._screen_width, self._screen_height = self._get_screen_dimensions()
        # Guard against huge steps (e.g. after the PC wakes from sleep)
        delta = min(delta, 0.05)
        self._last_pet_size = pet_size

        # 1. DRAGGING STATE
        if self._is_dragging or self._state == PetState.DRAG:
            return

        # 2. FALLING / THROWN STATE (ballistic physics with bounces)
        if self._state == PetState.FALL:
            self._step_physics(delta, now, pet_size)
            return

        # 2b. PERCHED ON A WINDOW: ride along / fall when it goes away
        if self.follow_cursor or self.surface_provider is None:
            self._perch = None
        if self._perch is not None and not self._follow_perch(pet_size):
            return

        # 3. LANDING STATE
        if self._state == PetState.LAND:
            if now >= self._state_until:
                self._transition(PetState.IDLE)
            return

        # 3b. EXPLICIT ACTION EMOTES / SKILLS
        ACTION_STATES = (
            PetState.ROARING, PetState.JUMPING, PetState.WORK, PetState.HAPPY,
            PetState.IDEA, PetState.SHRUG, PetState.CRY, PetState.SAD,
            PetState.SIT, PetState.MUSIC, PetState.SLEEP, PetState.WAKING, PetState.BLINKING
        )
        if self._state in ACTION_STATES:
            if now < self._state_until:
                return
            else:
                self._advance_state()
                return

        # 4. CURSOR FOLLOWING MODE
        if self.follow_cursor and cursor_x is not None and cursor_y is not None:
            target_x = float(cursor_x - pet_size // 2)
            target_y = float(cursor_y - pet_size // 2)

            dx = target_x - self._x
            dy = target_y - self._y
            dist = math.hypot(dx, dy)

            # Detect mouse movement
            if math.hypot(cursor_x - self._last_cursor_pos[0], cursor_y - self._last_cursor_pos[1]) > 5:
                self._last_user_action = now
                self._last_cursor_pos = (cursor_x, cursor_y)
                if self._state == PetState.SLEEP:
                    self._transition(PetState.WAKING)

            arrival_threshold = max(20.0, pet_size * 0.35)

            if dist > arrival_threshold and self._state != PetState.SLEEP:
                speed = self.walk_speed * 1.3
                step = min(dist, speed * delta)
                self._x += (dx / dist) * step
                self._y += (dy / dist) * step

                if dx < -4 and self._state != PetState.WALK_LEFT:
                    self._transition(PetState.WALK_LEFT)
                elif dx > 4 and self._state != PetState.WALK_RIGHT:
                    self._transition(PetState.WALK_RIGHT)
            else:
                if self._state in (PetState.WALK_LEFT, PetState.WALK_RIGHT):
                    self._transition(PetState.IDLE)

        else:
            # "Climb" command: walk to the chosen window, then hop up
            if self._climb_target is not None and self._climb_step(now, pet_size):
                return

            # Autonomous roam mode
            if self._state == PetState.WALK_LEFT:
                self._x -= self.walk_speed * delta
            elif self._state == PetState.WALK_RIGHT:
                self._x += self.walk_speed * delta

            left, right, floor_y = self._bounds_at(self._x, self._y, pet_size)
            if self._x <= left and self._state == PetState.WALK_LEFT:
                self._transition(PetState.WALK_RIGHT)
            elif self._x >= right and self._state == PetState.WALK_RIGHT:
                self._transition(PetState.WALK_LEFT)

            # Walking along a window ledge: turn around or step off the end
            if self._perch is not None and self._check_ledge_ends(pet_size):
                return

            # Multi-monitor: walked off a shorter screen onto a taller one →
            # drop down to the new floor; walked onto a shorter one → step up.
            if self._perch is None and self._state in (PetState.WALK_LEFT, PetState.WALK_RIGHT):
                if self._y < floor_y - 20:
                    self._vx = self._vy = 0.0
                    self._was_thrown = False
                    self._bounces = 0
                    self._peak_impact = 0.0
                    self._transition(PetState.FALL)
                    return
                if self._y > floor_y + FLOOR_MARGIN:
                    self._y = floor_y

        # Check inactivity -> sleep
        if (self._state not in (PetState.SLEEP, PetState.WAKING) and
                now - self._last_user_action > self.inactivity_sleep):
            if self._state != PetState.SLEEP:
                self._transition(PetState.SLEEP)

        # Autonomous state transitions
        if now >= self._state_until:
            self._advance_state()

        # Boundaries clamp
        self._x, self._y = self._clamp_to_desktop(self._x, self._y, pet_size)

    # ── physics ───────────────────────────────────────────────────────────────

    def _release_velocity(self, now: float) -> tuple[float, float]:
        """Estimate hand velocity from the last ~90 ms of drag samples."""
        recent = [s for s in self._drag_samples if now - s[0] <= 0.09]
        if len(recent) < 2:
            return 0.0, 0.0
        t0, x0, y0 = recent[0]
        t1, x1, y1 = recent[-1]
        # If the mouse stopped before release, it's a drop, not a throw.
        if now - t1 > 0.05:
            return 0.0, 0.0
        dt = max(t1 - t0, 1e-3)
        return (x1 - x0) / dt, (y1 - y0) / dt

    def _step_physics(self, delta: float, now: float, pet_size: int):
        left, right, floor_y = self._bounds_at(self._x, self._y, pet_size)
        _, top, _, _ = self._virtual_rect()

        old_y = self._y
        self._vy += GRAVITY * delta
        if not self._hopping:   # hops are aimed precisely, so no drag
            self._vx *= max(0.0, 1.0 - AIR_DRAG * delta)
        self._x += self._vx * delta
        self._y += self._vy * delta

        # Side walls
        if self._x < left:
            self._x = left
            self._vx = abs(self._vx) * WALL_RESTITUTION
        elif self._x > right:
            self._x = right
            self._vx = -abs(self._vx) * WALL_RESTITUTION

        # Ceiling (allow transparent top margin above screen when hopping onto high windows)
        ceiling = float(top) - pet_size * 0.65
        if self._y < ceiling:
            self._y = ceiling
            self._vy = abs(self._vy) * 0.4

        # Re-check floor: x may have moved onto a different monitor
        _, _, floor_y = self._bounds_at(self._x, self._y, pet_size)

        # Falling past a window ledge? Land on it.
        ledge = None
        if self._vy > 0:
            ledge = self._ledge_crossed(old_y, pet_size)
            if ledge is not None:
                floor_y = min(floor_y, self._stand_y(ledge, pet_size))

        if self._y >= floor_y:
            self._y = floor_y
            impact = self._vy
            self._peak_impact = max(self._peak_impact, impact)
            if self._was_thrown and impact > BOUNCE_MIN_VY and self._bounces < 4:
                self._bounces += 1
                self._vy = -impact * FLOOR_RESTITUTION
                self._vx *= GROUND_FRICTION
                return
            # Come to rest
            self._landing_event = {
                "thrown": self._was_thrown,
                "impact": self._peak_impact,
                "bounces": self._bounces,
                "dizzy": self._was_thrown and self._peak_impact >= DIZZY_IMPACT,
                "perched": ledge is not None,
                "hop": self._hopping,
            }
            self._perch = ledge
            self._vx = self._vy = 0.0
            self._was_thrown = False
            self._hopping = False
            self._transition(PetState.LAND)
            self._state_until = now + 0.35

    # ── state machine ─────────────────────────────────────────────────────────

    def _advance_state(self):
        s = self._state
        if s in (PetState.DRAG, PetState.FALL):
            return
        if s == PetState.SLEEP:
            self._transition(PetState.WAKING)
            self._last_user_action = time.monotonic()
        elif s in (PetState.WAKING, PetState.LAND):
            self._transition(PetState.IDLE)
        elif s in (PetState.HAPPY, PetState.ROARING, PetState.JUMPING,
                   PetState.BLINKING, PetState.IDEA, PetState.WORK,
                   PetState.CRY, PetState.SHRUG):
            self._transition(PetState.IDLE)
        elif s in (PetState.SIT, PetState.SAD):
            self._transition(PetState.IDLE)
        else:
            if self.follow_cursor:
                playful_choices = [
                    PetState.IDLE, PetState.IDEA, PetState.WORK,
                    PetState.BLINKING, PetState.SHRUG, PetState.HAPPY
                ]
                next_s = random.choice(playful_choices)
            else:
                if self._try_hop():
                    return
                choices = list(IDLE_TRANSITIONS.keys())
                weights = list(IDLE_TRANSITIONS.values())
                if s in (PetState.WALK_LEFT, PetState.WALK_RIGHT):
                    next_s = random.choices(
                        [PetState.IDLE, PetState.SIT, PetState.IDEA,
                         PetState.WORK, PetState.WALK_LEFT, PetState.WALK_RIGHT],
                        weights=[25, 15, 10, 10, 20, 20]
                    )[0]
                else:
                    next_s = random.choices(choices, weights=weights)[0]
            self._transition(next_s)

    def _transition(self, new_state: PetState):
        self._state = new_state
        self._schedule_next(new_state)

    def _schedule_next(self, state: PetState):
        lo, hi = STATE_DURATION.get(state, (2.0, 4.0))
        self._state_until = time.monotonic() + random.uniform(lo, hi)

    # ── helpers ───────────────────────────────────────────────────────────────

    # ── window perching ───────────────────────────────────────────────────────

    @staticmethod
    def _stand_y(surface, pet_size: int) -> float:
        return surface.top - pet_size + pet_size * SURFACE_SINK

    def _surfaces(self, pet_size: int) -> list:
        """Ledges this pet can stand on (wide enough, on-screen, above floor)."""
        if self.surface_provider is None or self.follow_cursor:
            return []
        try:
            surfaces = self.surface_provider() or []
        except Exception:
            return []
        _, vt, _, _ = self._virtual_rect()
        out = []
        for s in surfaces:
            if s.right - s.left < pet_size * 0.9:
                continue
            sy = self._stand_y(s, pet_size)
            if sy < vt - pet_size * 0.65:
                continue
            mid = (s.left + s.right) / 2 - pet_size / 2
            _, _, floor_y = self._bounds_at(mid, sy, pet_size)
            if sy > floor_y - 30:
                continue
            out.append(s)
        return out

    def _ledge_crossed(self, old_y: float, pet_size: int):
        """Highest ledge the pet's feet passed through during this step."""
        cx = self._x + pet_size / 2
        best, best_y = None, None
        for s in self._surfaces(pet_size):
            sy = self._stand_y(s, pet_size)
            if old_y <= sy + 1 and self._y >= sy and s.left <= cx <= s.right:
                if best_y is None or sy < best_y:
                    best, best_y = s, sy
        return best

    def _fall_off(self, vx: float = 0.0, vy: float = 0.0):
        self._perch = None
        self._hopping = False
        self._was_thrown = False
        self._bounces = 0
        self._peak_impact = 0.0
        self._vx, self._vy = vx, vy
        self._transition(PetState.FALL)

    def _follow_perch(self, pet_size: int) -> bool:
        """Move with the window we're standing on. False if we fell off."""
        mine = [s for s in self._surfaces(pet_size) if s.hwnd == self._perch.hwnd]
        if not mine:
            self._fall_off()
            return False
        ref = mine[0]
        self._x += ref.win_left - self._perch.win_left
        self._y = self._stand_y(ref, pet_size)
        cx = self._x + pet_size / 2
        seg = next((s for s in mine if s.left - 2 <= cx <= s.right + 2), None)
        if seg is None:     # our spot got covered by another window
            self._fall_off()
            return False
        self._perch = seg
        return True

    def _check_ledge_ends(self, pet_size: int) -> bool:
        """Turn around or step off at the ends of the ledge. True if fell."""
        s = self._perch
        lo = s.left - pet_size * 0.25
        hi = s.right - pet_size * 0.75
        going_left = self._state == PetState.WALK_LEFT
        going_right = self._state == PetState.WALK_RIGHT
        if (going_left and self._x <= lo) or (going_right and self._x >= hi):
            if random.random() < WALK_OFF_CHANCE:
                direction = -1.0 if going_left else 1.0
                self._fall_off(vx=direction * self.walk_speed * 1.2, vy=-160.0)
                return True
            self._x = lo if going_left else hi
            self._transition(PetState.WALK_RIGHT if going_left else PetState.WALK_LEFT)
        return False

    def climb_now(self) -> str:
        """Go and climb the nearest window: hop if it's close, else walk there first.

        Returns "hop", "walk", or why it can't: "no_windows", "too_high" (every
        window's top edge is too close to the top of the screen, e.g. maximized),
        "busy" (being dragged / falling).
        """
        self._climb_target = None
        if self.surface_provider is None:
            return "no_windows"
        if self._is_dragging or self._state in (PetState.DRAG, PetState.FALL):
            return "busy"
        size = self._last_pet_size
        cx = self._x + size / 2
        best = None
        for surf in self._surfaces(size):
            if self._perch is not None and surf.hwnd == self._perch.hwnd:
                continue
            height = self._y - self._stand_y(surf, size)
            if height < 40.0:
                continue                      # already at / above that ledge
            target_cx = min(max(cx, surf.left + size * 0.5), surf.right - size * 0.5)
            dist = abs(target_cx - cx)
            if best is None or dist < best[0]:
                best = (dist, surf, target_cx, height)
        if best is None:
            try:
                raw = self.surface_provider() or []
            except Exception:
                raw = []
            return "too_high" if raw else "no_windows"
        dist, surf, target_cx, height = best
        if dist <= CLIMB_REACH or self._perch is not None:
            self._hop_to(height, target_cx - cx)
            return "hop"
        self._climb_target = (surf.hwnd, time.monotonic() + CLIMB_GIVE_UP)
        self._transition(PetState.WALK_RIGHT if target_cx > cx else PetState.WALK_LEFT)
        self._state_until = time.monotonic() + CLIMB_GIVE_UP
        return "walk"

    def _climb_step(self, now: float, pet_size: int) -> bool:
        """While walking to a climb target. True when this frame was handled."""
        hwnd, give_up = self._climb_target
        if now > give_up or self._state not in (PetState.WALK_LEFT, PetState.WALK_RIGHT):
            self._climb_target = None
            return False
        cx = self._x + pet_size / 2
        surf = next((sf for sf in self._surfaces(pet_size) if sf.hwnd == hwnd
                     and self._y - self._stand_y(sf, pet_size) >= 40.0), None)
        if surf is None:                      # window closed / moved out of reach
            self._climb_target = None
            return False
        target_cx = min(max(cx, surf.left + pet_size * 0.5), surf.right - pet_size * 0.5)
        dx = target_cx - cx
        if abs(dx) <= CLIMB_REACH * 0.6:
            self._climb_target = None
            self._hop_to(self._y - self._stand_y(surf, pet_size), dx)
            return True
        want = PetState.WALK_RIGHT if dx > 0 else PetState.WALK_LEFT
        if self._state != want:
            self._state = want
        return False

    def _hop_to(self, height: float, dx: float):
        """Ballistic jump that lands ``height`` px up and ``dx`` px across."""
        vy = -math.sqrt(2.0 * GRAVITY * (height + HOP_OVERSHOOT))
        t_total = (-vy / GRAVITY) + math.sqrt(2.0 * HOP_OVERSHOOT / GRAVITY)
        self._fall_off(vx=dx / t_total, vy=vy)
        self._hopping = True

    def _try_hop(self, force: bool = False) -> bool:
        """Maybe jump up onto a nearby window ledge (ballistic arc)."""
        if (self.follow_cursor and not force) or self.surface_provider is None:
            return False
        if not force:
            chance = HOP_CHANCE_PERCHED if self._perch is not None else HOP_CHANCE
            if random.random() > chance:
                return False
        size = self._last_pet_size
        cx = self._x + size / 2
        options = []
        for s in self._surfaces(size):
            if self._perch is not None and s.hwnd == self._perch.hwnd:
                continue
            if s.right - s.left < size:
                continue
            height = self._y - self._stand_y(s, size)
            if not (40.0 <= height <= HOP_MAX_HEIGHT):
                continue
            target_cx = min(max(cx, s.left + size * 0.5), s.right - size * 0.5)
            if not force and abs(target_cx - cx) > HOP_MAX_DIST:
                continue
            options.append((height, target_cx - cx))
        if not options:
            return False
        height, dx = random.choice(options)
        self._hop_to(height, dx)
        return True

    @staticmethod
    def _virtual_rect() -> tuple[int, int, int, int]:
        """(left, top, right, bottom) of the whole multi-monitor desktop."""
        app = QApplication.instance()
        if app:
            screen = app.primaryScreen()
            if screen:
                g = screen.virtualGeometry()
                return g.x(), g.y(), g.x() + g.width(), g.y() + g.height()
        return 0, 0, 1920, 1080

    @staticmethod
    def _screen_geometry_at(cx: float, cy: float):
        """Geometry of the screen under (cx, cy), else the nearest one by x."""
        app = QApplication.instance()
        if not app:
            return None
        screen = app.screenAt(QPoint(int(cx), int(cy)))
        if screen is None:
            best, best_d = None, None
            for sc in app.screens():
                g = sc.geometry()
                if g.x() <= cx < g.x() + g.width():
                    d = abs(cy - (g.y() + g.height() / 2))
                    if best_d is None or d < best_d:
                        best, best_d = sc, d
            screen = best or app.primaryScreen()
        return screen.geometry() if screen else None

    def _bounds_at(self, x: float, y: float, pet_size: int) -> tuple[float, float, float]:
        """(min_x, max_x, floor_y) for a pet whose top-left is at (x, y)."""
        vl, _, vr, _ = self._virtual_rect()
        g = self._screen_geometry_at(x + pet_size / 2, y + pet_size / 2)
        if g is None:
            floor_y = float(self._screen_height - pet_size - FLOOR_MARGIN)
        else:
            floor_y = float(g.y() + g.height() - pet_size - FLOOR_MARGIN)
        return float(vl), float(vr - pet_size), floor_y

    def _clamp_to_desktop(self, x: float, y: float, pet_size: int) -> tuple[float, float]:
        vl, vt, vr, vb = self._virtual_rect()
        x = max(float(vl), min(x, float(vr - pet_size)))
        y = max(float(vt), min(y, float(vb - pet_size)))
        return x, y

    @staticmethod
    def _get_screen_dimensions() -> tuple[int, int]:
        app = QApplication.instance()
        if app:
            screen = app.primaryScreen()
            if screen:
                geom = screen.geometry()
                return geom.width(), geom.height()
        return 1920, 1080


# Map PetState → animation name string
STATE_TO_ANIM = {
    PetState.IDLE:       "idle",
    PetState.WALK_LEFT:  "walk_left",
    PetState.WALK_RIGHT: "walk_right",
    PetState.SIT:        "sit",
    PetState.SLEEP:      "sleep",
    PetState.WAKING:     "wake",
    PetState.BLINKING:   "blink",
    PetState.HAPPY:      "happy",
    PetState.IDEA:       "idea",
    PetState.WORK:       "work",
    PetState.CRY:        "cry",
    PetState.SAD:        "sad",
    PetState.SHRUG:      "shrug",
    PetState.ROARING:    "roar",
    PetState.JUMPING:    "jump",
    PetState.DRAG:       "drag",
    PetState.FALL:       "fall",
    PetState.LAND:       "land",
    PetState.MUSIC:      "music",
}
