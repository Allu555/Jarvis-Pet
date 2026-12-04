import ctypes
import os
import ctypes.wintypes
import random
import time
from typing import Optional, List

from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QPainter, QPixmap, QImage, QAction, QCursor
from PySide6.QtWidgets import QWidget, QApplication, QMenu

from animation import AnimationController, PET_PACKS, PET_TYPES, SPRITE_DIR
from movement import MovementController, STATE_TO_ANIM, PetState
from settings import Settings, SettingsDialog, parse_rgba_color
from speech_bubble import SpeechBubble
from media_card import MediaNotificationCard
from origin_island import OriginIsland
from beat import shared_beat
from island_events import island_bus
from activity import ActivityMonitor
from pet_manager import PetManager
from reactions import ReactionMonitor, seconds_since_last_input
from pet_care import care_store, SNACKS, NAG_MESSAGES
from pet_link import JarvisLink
from window_surfaces import shared_provider
import startup

# ── Win32 constants ───────────────────────────────────────────────────────────
GWL_EXSTYLE      = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WM_NCHITTEST     = 0x0084
HTTRANSPARENT    = -1
HTCLIENT         = 1

_user32 = ctypes.windll.user32

_user32.GetWindowLongW.argtypes  = [ctypes.wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype   = ctypes.c_long
_user32.SetWindowLongW.argtypes  = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowLongW.restype   = ctypes.c_long
# Do NOT constrain GetWindowRect.argtypes globally; pygetwindow and other libraries pass custom RECT structures
_user32.GetWindowRect.restype    = ctypes.wintypes.BOOL
HWND_TOPMOST     = -1
SWP_NOSIZE       = 0x0001
SWP_NOMOVE       = 0x0002
SWP_NOACTIVATE   = 0x0010
SWP_SHOWWINDOW   = 0x0040

_user32.SetWindowPos.argtypes = [
    ctypes.wintypes.HWND, ctypes.wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_uint
]
_user32.SetWindowPos.restype = ctypes.wintypes.BOOL


def _hwnd(widget: QWidget) -> int:
    return int(widget.winId())


def _apply_extended_styles(hwnd: int):
    style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
    _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)


class LionWindow(QWidget):
    FRAME_MS = 16   # ~60 fps: butter-smooth high refresh rate movement and physics

    def setVisible(self, visible: bool):
        # Game mode (game_mode.py) hides us; nothing may bring us back until it ends
        if visible and getattr(self, "_game_hidden", False):
            return
        super().setVisible(visible)


    def __init__(self, settings: Settings, is_secondary: bool = False):
        super().__init__(None)
        self._settings = settings
        self.is_secondary = is_secondary
        self._paused = False
        self._last_frame_time = time.monotonic()
        self._pet_size = settings.pet_size

        self._anim = AnimationController(
            fps=settings.animation_fps,
            pet_type=settings.get("selected_pet", "alien")
        )
        self._move = MovementController(
            walk_speed=settings.walk_speed,
            inactivity_sleep=25.0,
            follow_cursor=settings.get("follow_cursor", True),
        )

        self._activity = ActivityMonitor()
        self._bubble = SpeechBubble()
        self._media_card = MediaNotificationCard(
            card_style=settings.get("card_style", "glass")
        )
        self._island = OriginIsland(settings=self._settings) if not self.is_secondary else None

        self._current_pixmap, _ = self._anim.tick(self._pet_size)
        self._click_timestamps: List[float] = []
        self._is_mouse_down = False
        self._is_dragging = False
        self._drag_start_pos = QPoint(0, 0)
        self._drag_offset = QPoint(0, 0)

        self._last_music_state = False
        self._last_auto_talk = time.monotonic()
        self._beat_pulse = 0.0          # 0..1 squash on each music beat
        self._focus_quiet = False       # Focus mode on the island: pets keep quiet

        # Window ledges the pet can climb onto
        if settings.get("window_perching", True):
            self._move.surface_provider = shared_provider()

        # Smart context reactions (battery, CPU, late night, breaks)
        self._reactions = ReactionMonitor()

        # Pet care: needs, mood & levels (see pet_care.py)
        self._next_care_tick = time.monotonic() + 5.0

        # JARVIS body link: the primary pet animates & speaks JARVIS's replies
        self._jarvis_busy = False
        self._jarvis_link = None
        if not self.is_secondary and settings.get("jarvis_link", True):
            self._jarvis_link = JarvisLink(self)
            self._jarvis_link.event_received.connect(self._on_jarvis_event)

        island_bus().event.connect(self._on_island_event)

        self._build_window()
        self._setup_timer()

        # Register in central multi-pet manager
        PetManager.instance().register_pet(self)
        if not self.is_secondary:
            PetManager.instance().interactions_enabled = bool(settings.get("pet_interactions", True))

        if self._island and self._settings.get("enable_island", True):
            self._island.show()

        # Initial welcome speech for primary pet
        if not self.is_secondary:
            QTimer.singleShot(1500, self._show_welcome)

    # ── Properties & Helpers ──────────────────────────────────────────────────

    @property
    def pet_type(self) -> str:
        return self._anim.pet_type

    @property
    def pet_size(self) -> int:
        return self._pet_size

    def set_pos(self, x: int, y: int):
        self._move.set_position(x, y, self._pet_size)
        self.move(self._move.x, self._move.y)
        self._bubble.update_position(self._move.x, self._move.y, self._pet_size)
        self._media_card.update_position(self._move.x, self._move.y, self._pet_size)

    # ── Window setup ──────────────────────────────────────────────────────────

    def _build_window(self):
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setWindowTitle("PixelPet")

        self.setGeometry(self._move.x, self._move.y, self._pet_size, self._pet_size)
        self.show()
        self.raise_()

        _apply_extended_styles(_hwnd(self))

    def _show_welcome(self):
        self._bubble.show_message(
            "Hi there! ✨ I'm your desktop pet!\nRight-click to spawn more pets, or 5-click to toggle follow!",
            self._move.x, self._move.y, self._pet_size, duration=5.0
        )

    # ── Timer / game loop ─────────────────────────────────────────────────────

    def _setup_timer(self):
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.start(self.FRAME_MS)

    def _tick(self):
        now = time.monotonic()
        delta = now - self._last_frame_time
        self._last_frame_time = now

        if self._paused:
            return

        # Island #21: perched pet sits on the pill's top edge instead of walking
        perch = None
        if self._island and self._island.isVisible() and hasattr(self._island, "perch_anchor"):
            perch = self._island.perch_anchor(self._pet_size)
        if perch is not None and self._move.state != PetState.DRAG:
            self._move.set_position(perch[0], perch[1], self._pet_size)
            if self._move.state not in (PetState.SIT, PetState.HAPPY):
                self._move.trigger_action("sit")
            self._move._state_until = time.monotonic() + 0.6
        else:
            perch = None
            cursor_pos = QCursor.pos()
            self._move.update(
                delta,
                cursor_x=cursor_pos.x(),
                cursor_y=cursor_pos.y(),
                pet_size=self._pet_size,
            )

        # Update island follower anchor if primary pet (not while perched on it)
        if perch is None and self._island and self._island.isVisible():
            self._island.set_pet_anchor(self._move.x, self._move.y, self._pet_size)

        # 1. Real-time typing detection -> Working mode
        is_typing = self._activity.is_user_typing()
        if is_typing:
            if self._move.state not in (PetState.DRAG, PetState.FALL):
                if self._move.state != PetState.WORK:
                    self._move.trigger_work()
                    self._anim.set_state("work")

        # 2. Music detection & automatic dancing
        is_music, category = self._activity.update()
        if is_music and not self._last_music_state:
            self._last_music_state = True
            if self._move.state not in (PetState.DRAG, PetState.FALL) and not is_typing:
                self._move.trigger_music()
                self._anim.set_state("music")
                song = self._activity._detect_song() or "Playing Music"
                self._media_card.show_card(song, self._move.x, self._move.y, self._pet_size, duration=8.0)
        elif not is_music and self._last_music_state:
            self._last_music_state = False

        # 2b. Throw / drop landing reactions
        if self._move.state not in (PetState.DRAG, PetState.FALL, PetState.LAND):
            landing = self._move.pop_landing_event()
            if landing:
                self._react_to_landing(landing)

        # 2a. Dance to the beat: squash in time with the music's peaks
        pulse = 0.0
        if self._move.state == PetState.MUSIC and self._settings.get("beat_dance", True):
            pulse, _energy = shared_beat().poll()
        beat_changed = abs(pulse - self._beat_pulse) > 0.01
        self._beat_pulse = pulse

        # 2c. Smart context reactions (only one pet speaks for the system)
        if (not self.is_secondary and not self._jarvis_busy and not self._focus_quiet
                and self._settings.get("smart_reactions", True)
                and self._move.state not in (PetState.DRAG, PetState.FALL, PetState.LAND)):
            reaction = self._reactions.poll(now)
            if reaction:
                self._last_auto_talk = now
                self._move.trigger_action(reaction.anim)
                self._bubble.show_message(reaction.message, self._move.x, self._move.y,
                                          self._pet_size, duration=reaction.duration)

        # 2d. Pet care: needs, mood-driven behaviour, level-ups
        if now >= self._next_care_tick:
            self._next_care_tick = now + 5.0
            self._care_tick()

        # 3. Periodic companion chat (every 50-70s)
        if not self._jarvis_busy and not self._focus_quiet and now - self._last_auto_talk > random.uniform(50.0, 70.0):
            self._last_auto_talk = now
            if self._move.state not in (PetState.DRAG, PetState.FALL, PetState.SLEEP):
                msg = self._activity.get_context_message()
                self._bubble.show_message(msg, self._move.x, self._move.y, self._pet_size, duration=4.0)

        anim_name = STATE_TO_ANIM.get(self._move.state, "idle")
        self._anim.set_state(anim_name)

        # Advance animation and get pre-scaled frame
        raw, frame_changed = self._anim.tick(self._pet_size)
        self._current_pixmap = raw

        new_x, new_y = self._move.x, self._move.y
        pos_changed = (self.x() != new_x or self.y() != new_y)
        if pos_changed:
            self.move(new_x, new_y)
            self._bubble.update_position(new_x, new_y, self._pet_size)
            self._media_card.update_position(new_x, new_y, self._pet_size)

        # Adaptive frame rate: 16ms when walking/moving/active; 60ms when resting/idle/sleeping (75% lower CPU)
        is_moving_fast = (
            pos_changed
            or self._move.state in (PetState.WALK_LEFT, PetState.WALK_RIGHT, PetState.JUMPING, PetState.FALL, PetState.DRAG)
            or self._is_dragging
            or self._move.is_perched      # ride smoothly when the window moves
            or self._move.state == PetState.MUSIC and self._settings.get("beat_dance", True)
            or (self._bubble and self._bubble.isVisible())
            or (self._media_card and self._media_card.isVisible())
        )
        target_ms = self.FRAME_MS if is_moving_fast else 60
        if self._timer.interval() != target_ms:
            self._timer.setInterval(target_ms)

        # Ultra-low idle usage: only trigger widget repaint when frame advanced or moved
        if frame_changed or pos_changed or beat_changed or (self._bubble and self._bubble.isVisible()) or (self._media_card and self._media_card.isVisible()):
            self.update()

    # ── Painting ──────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        if self._current_pixmap is None or self._current_pixmap.isNull():
            self._current_pixmap, _ = self._anim.tick(self._pet_size)
        if self._current_pixmap is None or self._current_pixmap.isNull():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._beat_pulse > 0.01:
            b = self._beat_pulse
            size = float(self._pet_size)
            painter.translate(size / 2.0, size)
            painter.scale(1.0 + 0.05 * b, 1.0 - 0.09 * b)
            painter.translate(-size / 2.0, -size)
        painter.drawPixmap(0, 0, self._current_pixmap)
        painter.end()

    # ── Click-through via WM_NCHITTEST ────────────────────────────────────────

    def nativeEvent(self, event_type: bytes, message) -> tuple:
        if event_type == b"windows_generic_MSG":
            msg = ctypes.cast(
                int(message),
                ctypes.POINTER(ctypes.wintypes.MSG)
            ).contents
            if msg.message == WM_NCHITTEST:
                lp = msg.lParam
                sx = ctypes.c_int16(lp & 0xFFFF).value
                sy = ctypes.c_int16((lp >> 16) & 0xFFFF).value
                rect = ctypes.wintypes.RECT()
                _user32.GetWindowRect(_hwnd(self), ctypes.byref(rect))
                lx = sx - rect.left
                ly = sy - rect.top
                if self._is_opaque(lx, ly):
                    return True, HTCLIENT
                return True, HTTRANSPARENT
        return super().nativeEvent(event_type, message)

    def _is_opaque(self, lx: int, ly: int) -> bool:
        size = self._pet_size
        if lx < 0 or ly < 0 or lx >= size or ly >= size:
            return False
        img = self._anim.current_frame_image(size)
        if img is None or img.isNull():
            return False
        alpha = (img.pixel(lx, ly) >> 24) & 0xFF
        return alpha > 30

    # ── Mouse events ──────────────────────────────────────────────────────────

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._is_mouse_down = True
            self._is_dragging = False
            self._drag_start_pos = event.globalPosition().toPoint()
            self._drag_offset = event.position().toPoint()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self._move.trigger_work()
            self._anim.set_state("work")
            self._bubble.show_message("Working on my hologram tablet! 💻", self._move.x, self._move.y, self._pet_size)
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if self._is_mouse_down:
            delta = (event.globalPosition().toPoint() - self._drag_start_pos).manhattanLength()
            if delta > 4:
                target_pos = event.globalPosition().toPoint() - self._drag_offset
                if not self._is_dragging:
                    self._is_dragging = True
                    self._move.start_drag(target_pos.x(), target_pos.y())
                    self._anim.set_state("drag")
                else:
                    self._move.drag_to(target_pos.x(), target_pos.y(), self._pet_size)
                self.move(self._move.x, self._move.y)
                self._bubble.update_position(self._move.x, self._move.y, self._pet_size)
                self._media_card.update_position(self._move.x, self._move.y, self._pet_size)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            now = time.monotonic()
            if self._is_dragging:
                self._is_dragging = False
                self._move.end_drag(self._pet_size)
                anim_name = STATE_TO_ANIM.get(self._move.state, "idle")
                self._anim.set_state(anim_name)
            elif self._is_mouse_down and self._island is not None and getattr(self._island, "pet_is_perched", lambda: False)():
                # Click on a perched pet: hop down to the desktop
                self._is_mouse_down = False
                self._island.set_pet_perched(False)
                self._move.start_drag(self._move.x, self._move.y + 4)
                self._move.end_drag(self._pet_size)
                self._move.trigger_happy()
                self._bubble.show_message("Wheee! 🪂", self._move.x, self._move.y, self._pet_size, duration=2.0)
                return
            elif self._is_mouse_down:
                # ── 5-Click detection for follow toggle ──
                self._click_timestamps.append(now)
                self._click_timestamps = [t for t in self._click_timestamps if now - t <= 2.2]

                if len(self._click_timestamps) >= 5:
                    self._click_timestamps.clear()
                    self._move.follow_cursor = not self._move.follow_cursor
                    self._settings.follow_cursor = self._move.follow_cursor
                    self._settings.save()

                    if self._move.follow_cursor:
                        self._anim.set_state("happy")
                        self._bubble.show_message(
                            "🎯 Cursor Following: ON!\nI'm following you everywhere!",
                            self._move.x, self._move.y, self._pet_size, duration=3.5
                        )
                    else:
                        self._anim.set_state("shrug")
                        self._bubble.show_message(
                            "🐾 Cursor Following: OFF!\nRoaming around freely!",
                            self._move.x, self._move.y, self._pet_size, duration=3.5
                        )
                else:
                    # Single click reaction (also a little head-pat)
                    self._last_auto_talk = now
                    self._handle_care_events(self._care.pat(time.time()))
                    song = self._activity._detect_song()
                    if song:
                        self._media_card.show_card(song, self._move.x, self._move.y, self._pet_size, duration=8.0)
                        self._move.trigger_music()
                        self._anim.set_state("music")
                    else:
                        msg = self._activity.get_context_message()
                        self._bubble.show_message(msg, self._move.x, self._move.y, self._pet_size, duration=3.5)

                        choice = random.choice(["happy", "idea", "shrug", "blink"])
                        if choice == "happy":
                            self._move.trigger_happy()
                            self._anim.set_state("happy")
                        elif choice == "idea":
                            self._move.trigger_idea()
                            self._anim.set_state("idea")
                        elif choice == "shrug":
                            self._move.trigger_shrug()
                            self._anim.set_state("shrug")
                        else:
                            self._move.trigger_action("blink")
                            self._anim.set_state("blink")

            self._is_mouse_down = False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            song = self._activity._detect_song()
            if song:
                self._move.trigger_music()
                self._anim.set_state("music")
                self._media_card.show_card(song, self._move.x, self._move.y, self._pet_size, duration=8.0)
            else:
                action = random.choice(["idea", "work", "jump"])
                if action == "idea":
                    self._move.trigger_idea()
                    self._anim.set_state("idea")
                    self._bubble.show_message("Eureka! I just had a bright idea! 💡", self._move.x, self._move.y, self._pet_size)
                elif action == "work":
                    self._move.trigger_work()
                    self._anim.set_state("work")
                    self._bubble.show_message("Typing notes into my holo-pad! 💻", self._move.x, self._move.y, self._pet_size)
                else:
                    self._move.trigger_jump()
                    self._anim.set_state("jump")

    # ── Physics & JARVIS reactions ────────────────────────────────────────────

    def _say(self, text: str, duration: float = 3.5):
        self._bubble.show_message(text, self._move.x, self._move.y, self._pet_size, duration=duration)

    def _react_to_landing(self, ev: dict):
        if ev.get("thrown"):
            self._handle_care_events(self._care.fun(time.time(), ouch=bool(ev.get("dizzy"))))
        if ev.get("perched") and not ev.get("thrown"):
            if random.random() < 0.35:
                self._move.trigger_happy()
                self._say(random.choice([
                    "Nice view from up here! 🪟✨",
                    "Hop! Made it! 🐾",
                    "I'm the king of this window! 👑",
                ]), 2.5)
            return
        if ev.get("dizzy"):
            self._move.trigger_action("cry")
            self._say(random.choice([
                "Ouch! 😵‍💫 Everything's spinning…",
                "Hey! Not so hard! 💫",
                "I think I saw stars… ⭐😵",
            ]))
        elif ev.get("thrown") and ev.get("bounces", 0) >= 1:
            self._move.trigger_happy()
            self._say(random.choice([
                "Wheee! 🎢 Again! Again!",
                "Boing boing! 🏀✨",
                "That was fun! 😆",
            ]), 3.0)
        elif ev.get("thrown"):
            self._move.trigger_happy()
            if random.random() < 0.5:
                self._say("Nailed the landing! 🤸", 2.5)

    def _on_jarvis_event(self, event: str, text: str):
        # Island #26: high-rate mic level stream, never touches the pet itself
        if event == "mic_rms":
            if self._island is not None and hasattr(self._island, "on_jarvis_voice_rms"):
                try:
                    self._island.on_jarvis_voice_rms("listening", float(text or 0))
                except ValueError:
                    pass
            return
        # Island cards work even while the pet itself is paused
        if self._island is not None:
            if event == "confirm":
                self._island.show_jarvis_confirm(text)
            elif event == "confirm_done":
                self._island.dismiss_jarvis_confirm(text)
            elif event == "reminder":
                self._island.show_jarvis_reminder(text)
        if self._paused:
            return
        if event == "listening":
            self._jarvis_busy = True
            self._move.hold_action("sit", 10.0)
            self._say("👂 I'm listening…", 3.0)
        elif event == "thinking":
            self._jarvis_busy = True
            self._move.hold_action("idea", 30.0)
            self._say("Hmm, let me think… 🤔", 2.5)
        elif event == "working":
            self._jarvis_busy = True
            self._move.hold_action("work", 30.0)
            tool = text.replace("_", " ").strip() or "it"
            self._say(f"On it! ⚙️ {tool}", 2.5)
        elif event == "speaking":
            self._jarvis_busy = True
            shown = text if len(text) <= 220 else text[:217] + "…"
            duration = max(3.0, min(14.0, 1.5 + len(shown) / 14.0))
            self._move.hold_action("happy", duration)
            self._last_auto_talk = time.monotonic()
            self._say(shown, duration)
        elif event == "confirm":
            self._move.hold_action("idea", 6.0)
        elif event == "reminder":
            self._move.hold_action("jump", 1.5)
            self._say(f"⏰ {text}", 6.0)
        elif event == "idle":
            if self._jarvis_busy and self._move.state in (
                    PetState.SIT, PetState.IDEA, PetState.WORK, PetState.HAPPY):
                self._move.trigger_action("idle")
            self._jarvis_busy = False

    def _on_island_event(self, kind: str, text: str):
        """Things that happen on the Origin Island (see island_events.py)."""
        if kind == "focus_start":
            self._focus_quiet = True
            if self._bubble.isVisible():
                self._bubble.hide()
            if not self.is_secondary and not self._paused:
                self._move.hold_action("sit", 2.5)
                self._say("Focus time! I'll keep quiet 🤫", 2.5)
            return
        if kind in ("focus_end", "focus_done"):
            self._focus_quiet = False
        if self._paused or self._is_dragging or self._move.state in (PetState.DRAG, PetState.FALL):
            return
        primary = not self.is_secondary
        if kind == "focus_done":
            # every pet celebrates; the primary one says so and earns XP
            self._move.hold_action("jump" if self.is_secondary else "happy", 2.5)
            if primary:
                events = self._care.reward(20, happiness=10)
                self._say(f"🎉 {text} of focus — proud of you!", 4.0)
                if events:   # let the celebration be read before a level-up bubble
                    QTimer.singleShot(4200, lambda ev=events: self._handle_care_events(ev))
        elif self._focus_quiet:
            return
        elif kind in ("download_done", "copy_done") and primary:
            self._move.hold_action("jump", 1.2)
        elif kind == "todo_done" and primary:
            self._move.hold_action("happy", 1.5)
            self._handle_care_events(self._care.reward(4, happiness=3))
            self._say("✅ One down!", 2.0)
        elif kind == "timer_done" and primary:
            self._move.hold_action("jump", 1.5)
            self._say(f"⏰ {text or 'Timer'} is done!", 3.5)
        elif kind == "sports_highlight":
            self._move.hold_action("jump" if self.is_secondary else "happy", 2.5)
            if primary:
                self._say(f"🎉 {text}", 4.0)
        elif kind == "calendar_soon" and primary:
            self._move.hold_action("idea", 2.5)
            self._say(f"⏰ {text} starts soon!", 4.0)

    # ── Pet-to-pet interaction actor interface (see interactions.py) ─────────

    def is_available_for_interaction(self) -> bool:
        return (self.isVisible() and not self._paused and not self._jarvis_busy
                and not self._is_dragging
                and self._move.state in (PetState.IDLE, PetState.WALK_LEFT,
                                         PetState.WALK_RIGHT, PetState.SIT,
                                         PetState.BLINKING))

    def interaction_position(self) -> tuple:
        return self._move.x, self._move.y, self._pet_size

    def play_interaction_step(self, action: str, text: str, hold: float):
        if self._paused or self._is_dragging or self._move.state in (PetState.DRAG, PetState.FALL):
            return
        self._move.hold_action(action, hold)
        if text:
            self._last_auto_talk = time.monotonic()
            self._say(text, max(2.0, hold))

    def _toggle_pet_interactions(self, enabled: bool):
        self._settings.set("pet_interactions", enabled, save_now=True)
        PetManager.instance().interactions_enabled = enabled
        self._say("Pets will hang out together 🤝" if enabled else "Pets will keep to themselves 🙈", 2.5)

    # ── Pet care ──────────────────────────────────────────────────────────────

    @property
    def _care(self):
        return care_store().get(self.pet_type)

    def _care_tick(self):
        care = self._care
        state = self._move.state
        user_active = not self._paused and seconds_since_last_input() < 120
        events = care.advance(time.time(), sleeping=(state == PetState.SLEEP),
                              user_active=user_active)
        self._handle_care_events(events)
        care_store().maybe_save()
        if self._island is not None:
            try:
                self._island.set_pet_status(self._settings.selected_pet, care.level, care.fullness,
                                            care.energy, care.happiness, sleeping=(state == PetState.SLEEP))
            except Exception:
                pass

        # Mood nudges the pet's behaviour while it's just hanging around
        if self._paused or self._jarvis_busy or state != PetState.IDLE:
            return
        mood, roll = care.mood(), random.random()
        if mood == "tired" and roll < 0.15:
            self._move.trigger_sleep()
        elif mood in ("sad", "hungry") and roll < 0.08:
            self._move.trigger_sad()
        elif mood == "happy" and roll < 0.06:
            self._move.trigger_jump()

    def _handle_care_events(self, events):
        if self._focus_quiet:
            events = [e for e in events if not e.startswith("nag:")]
        for ev in events:
            if ev == "level_up":
                lvl = self._care.level
                self._move.hold_action("jump", 2.5)
                self._say(f"⭐ LEVEL UP! ⭐\nI'm now level {lvl}! Thanks for hanging out 💖", 4.5)
                if self._island:
                    try:
                        self._island.trigger_pet_emotion("happy")
                    except Exception:
                        pass
            elif ev.startswith("nag:") and self._settings.get("care_reminders", True):
                if self._jarvis_busy or self._paused or self._bubble.isVisible():
                    continue
                self._move.trigger_sad()
                self._say(NAG_MESSAGES.get(ev[4:], ""), 5.0)

    def _care_feed(self, snack: str):
        msg, anim, events = self._care.feed(snack, time.time())
        self._care_respond(msg, anim, events)

    def _care_play(self):
        msg, anim, events = self._care.play(time.time())
        self._care_respond(msg, anim, events)

    def _care_nap(self):
        self._move.trigger_sleep()
        self._say("Nap time… 😴💤", 2.5)

    def _care_respond(self, msg: str, anim: str, events):
        self._last_auto_talk = time.monotonic()
        self._move.trigger_action(anim)
        self._say(msg, 3.0)
        care_store().save()
        if events:
            QTimer.singleShot(2200, lambda: self._handle_care_events(events))

    def _toggle_care_reminders(self, enabled: bool):
        self._settings.set("care_reminders", enabled, save_now=True)

    def _toggle_window_perching(self, enabled: bool):
        self._settings.set("window_perching", enabled, save_now=True)
        for pet in PetManager.instance().pets:
            pet._move.surface_provider = shared_provider() if enabled else None
        self._say("Time to climb some windows! 🪟🧗" if enabled else "Staying on the ground 🐾", 2.5)

    def _climb_window_now(self):
        """Immediately leap onto an open, non-maximized window ledge."""
        if self._move.surface_provider is None:
            self._toggle_window_perching(True)
        if self._move.follow_cursor:
            self._move.follow_cursor = False
        if self._paused:
            self._toggle_pause(False)
        result = self._move.climb_now()
        if result == "hop":
            self._say("Up I go! 🪟🧗", 2.0)
        elif result == "walk":
            self._say("On my way to that window! 🧗", 2.5)
        elif result == "too_high":
            self._say("That window's top is too close to the top of the screen 😅\n"
                      "Un-maximize it (Win + ↓) or drag it lower and I'll climb it!", 5.0)
        elif result == "busy":
            self._say("Put me down first! 😄", 2.0)
        else:
            self._say("No windows to climb 🪟\nOpen one that isn't maximized and try again!", 4.0)

    def _toggle_smart_reactions(self, enabled: bool):
        self._settings.set("smart_reactions", enabled, save_now=True)
        self._say("Smart reactions ON 🧠✨" if enabled else "Smart reactions OFF 💤", 2.5)

    # ── Context menu ──────────────────────────────────────────────────────────

    def _show_context_menu(self, pos: QPoint):
        menu = QMenu()
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        # ── 1. Spawn Another Pet Submenu ──
        spawn_menu = menu.addMenu("Spawn Another Pet ➕")
        pet_options = [
            ("Streetwear Drip Cat 🕶️🪙", "drip_cat"),
            ("Gamer Kawaii Cat 🎧🌸", "gamer_cat"),
            ("Cyberpunk Neon Cat ⚡🕶️", "cyber_cat"),
            ("Explorer Cozy Cat 🎒📖", "explorer_cat"),
            ("Batman Cat 🦇🐱", "batman_cat"),
            ("Nezuko Kamado 🌸", "nezuko"),
            ("Zenitsu Agatsuma ⚡", "zenitsu"),
            ("Inosuke Hashibira 🐗", "inosuke"),
            ("Akaza (Upper Moon 3) ❄️", "akaza"),
            ("Tanjiro Kamado ⚔️", "tanjiro"),
            ("Kyojuro Rengoku 🔥⚔️", "rengoku"),
            ("Gojo Satoru 🤞✨", "gojo"),
            ("Naruto Uzumaki 🦊🍥", "naruto"),
            ("Luffy (Gear 5) 👒⚡", "luffy"),
            ("Iron Man (Mark 85) 🤖🔴", "ironman"),
            ("Pikachu ⚡💛", "pikachu"),
            ("Astro Bot 🤖💙", "astro_bot"),
            ("Deadpool ⚔️🔴", "deadpool"),
            ("Shiba Samurai 🐕⚔️", "shiba_samurai"),
            ("Shadow Dragon 🐉💜", "shadow_dragon"),
            ("Kid Goku 🥋", "goku"),
            ("Venom 🕷️", "venom"),
            ("Spider-Man 🕷️🕸️", "spiderman"),
            ("Ghost-Spider 🕷️🌸", "ghost_spider"),
            ("Allu 🕶️👟", "drip_boy"),
            ("Spider Mech (Vision Scout) 🕷️🤖", "spider_bot"),
            ("Mythical Dragon 🐉", "dragon"),
            ("Batman 🦇", "batman"),
            ("Gothic Butterfly 🦋", "goth_girl"),
            ("Anime Girl 🌸", "anime_girl"),
            ("Alien Pet 👽", "alien"),
            ("JCB Digger 🚜", "jcb"),
        ]
        pet_options += [(f"{label}  · pack", key) for key, label in PET_PACKS.items()]
        for label, pkey in pet_options:
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, pk=pkey: self._spawn_new_pet(pk))
            spawn_menu.addAction(act)

        spawn_menu.addSeparator()
        rnd_act = QAction("🎲 Spawn Random Pet", self)
        rnd_act.triggered.connect(self._spawn_random_pet)
        spawn_menu.addAction(rnd_act)
        packs_act = QAction("📂 Add Pet Packs… (open pets folder)", self)
        packs_act.triggered.connect(self._open_pet_packs_folder)
        spawn_menu.addAction(packs_act)

        menu.addSeparator()

        # ── 2. Switch Current Pet Submenu ──
        pets_menu = menu.addMenu("Switch This Pet 🐾")
        current_pet = self._anim.pet_type
        for label, pet_key in pet_options:
            pet_act = QAction(label, self)
            pet_act.setCheckable(True)
            pet_act.setChecked(current_pet == pet_key)
            pet_act.triggered.connect(lambda checked=False, pk=pet_key: self._select_pet(pk))
            pets_menu.addAction(pet_act)

        # ── 3. OriginOS Dynamic Island Submenu (if primary pet) ──
        if self._island:
            island_menu = menu.addMenu("OriginOS Dynamic Island 🏝️")

            island_toggle_act = QAction("Enable Dynamic Island ✨", self)
            island_toggle_act.setCheckable(True)
            island_toggle_act.setChecked(self._settings.get("enable_island", True))
            island_toggle_act.toggled.connect(self._toggle_island)
            island_menu.addAction(island_toggle_act)

            island_menu.addSeparator()

            self._add_island_extras_menu(island_menu)
            island_menu.addSeparator()

            island_themes_menu = island_menu.addMenu("Island Theme 🎨")
            theme_options = [
                ("OriginOS Obsidian Glass 🖤", "originos_dark"),
                ("Apple Dynamic Glass 🍎", "apple_dynamic"),
                ("Cyber Glow Neon ⚡", "cyber_glow"),
                ("Frosted Crystal Clear 🫧", "frosted_crystal"),
            ]
            cur_island_theme = self._settings.get("island_style", "originos_dark")
            for label, t_key in theme_options:
                t_act = QAction(label, self)
                t_act.setCheckable(True)
                t_act.setChecked(cur_island_theme == t_key)
                t_act.triggered.connect(lambda checked=False, tk=t_key: self._select_island_theme(tk))
                island_themes_menu.addAction(t_act)

            island_ambient_menu = island_menu.addMenu("Ambient Light Effect 🌟")
            ambient_options = [
                ("🎨 Adaptive Album Art Aura", "adaptive_album"),
                ("🌌 Aurora Borealis Flow", "aurora_borealis"),
                ("⚡ Cyberpunk Neon Strobe", "neon_cyber_pulse"),
                ("🌅 Synthwave Sunset Glow", "sunset_chroma"),
                ("🔥 Inferno Magma Pulse", "lava_fire_glow"),
                ("🌈 RGB Chroma Spectrum (360°)", "rainbow_flow"),
                ("✨ Apple Minimalist Frost", "minimal_frost"),
            ]
            cur_ambient_style = self._settings.get("island_ambient_style", "adaptive_album")
            for label, a_key in ambient_options:
                a_act = QAction(label, self)
                a_act.setCheckable(True)
                a_act.setChecked(cur_ambient_style == a_key)
                a_act.triggered.connect(lambda checked=False, ak=a_key: self._select_island_ambient_style(ak))
                island_ambient_menu.addAction(a_act)

            island_pos_menu = island_menu.addMenu("Island Position 📍")
            pos_options = [
                ("Top Screen Center (Notch) 🖥️", "top_notch"),
                ("Companion Follow Pet 🐾", "follow_pet"),
                ("Free Floating (Draggable) 📌", "floating"),
            ]
            cur_island_pos = self._settings.get("island_position", "top_notch")
            for label, p_key in pos_options:
                p_act = QAction(label, self)
                p_act.setCheckable(True)
                p_act.setChecked(cur_island_pos == p_key)
                p_act.triggered.connect(lambda checked=False, pk=p_key: self._select_island_position(pk))
                island_pos_menu.addAction(p_act)

            island_wave_menu = island_menu.addMenu("Audio Wave Style 🌊")
            wave_opts = [
                ("Android 13 Smooth Sine 🌊", "sine"),
                ("Harmonic Liquid Ribbon 🎶", "harmonic"),
                ("Neon Cyber Pulse ⚡", "cyber"),
            ]
            cur_wave = self._settings.get("wave_style", "sine")
            for label, w_key in wave_opts:
                w_act = QAction(label, self)
                w_act.setCheckable(True)
                w_act.setChecked(cur_wave == w_key)
                w_act.triggered.connect(lambda checked=False, wk=w_key: self._select_wave_style(wk))
                island_wave_menu.addAction(w_act)

            island_compact_menu = island_menu.addMenu("Compact Notch Status 📍")
            compact_opts = [
                ("Living Pet Eyes 🐾", "eyes"),
                ("Real-Time Network Speedometer ⚡", "network"),
                ("Mini Live Weather ⛅", "weather"),
                ("Hardware Vitals (CPU/RAM/Batt) 💻", "vitals"),
            ]
            cur_compact = self._settings.get("compact_idle_mode", "eyes")
            for label, c_key in compact_opts:
                c_act = QAction(label, self)
                c_act.setCheckable(True)
                c_act.setChecked(cur_compact == c_key)
                c_act.triggered.connect(lambda checked=False, ck=c_key: self._select_compact_status(ck))
                island_compact_menu.addAction(c_act)

            island_accent_menu = island_menu.addMenu("Color Accent 💎")
            accent_opts = [
                ("Adaptive Album Cover 🎨", "adaptive"),
                ("Cyberpunk Cyan 💎", "cyberpunk"),
                ("Tokyo Midnight Purple 💜", "tokyo"),
                ("Gold Titanium 👑", "gold"),
                ("Emerald Matrix 🍃", "emerald"),
                ("Crimson Red 🔴", "crimson"),
            ]
            cur_accent = self._settings.get("accent_theme", "adaptive")
            for label, ac_key in accent_opts:
                ac_act = QAction(label, self)
                ac_act.setCheckable(True)
                ac_act.setChecked(cur_accent == ac_key)
                ac_act.triggered.connect(lambda checked=False, ack=ac_key: self._select_accent_theme(ack))
                island_accent_menu.addAction(ac_act)

            # Island Transparency & Glass
            island_opacity_menu = island_menu.addMenu("Island Transparency & Glass 🫧")
            op_opts = [
                ("Solid AMOLED Black (100%) 🖤", 100),
                ("Frosted Crystal Glass (85%) ✨", 85),
                ("Translucent Glass (65%) 🌫️", 65),
                ("Clear Glass (45%) 💎", 45),
                ("Ultra Transparent (25%) 🪟", 25),
            ]
            cur_op = self._settings.get("background_opacity", 100)
            for label, op_val in op_opts:
                op_act = QAction(label, self)
                op_act.setCheckable(True)
                op_act.setChecked(abs(cur_op - op_val) <= 5)
                op_act.triggered.connect(lambda checked=False, val=op_val: self._select_island_opacity(val))
                island_opacity_menu.addAction(op_act)

            cycle_op_act = QAction("🔄 Cycle Transparency (Middle-Click)", self)
            cycle_op_act.triggered.connect(lambda: self._island.cycle_background_opacity() if self._island else None)
            island_opacity_menu.addAction(cycle_op_act)

            # Compact Notch Lyrics Toggle
            compact_lyrics_act = QAction("Show Lyrics in Compact Notch 🎵", self)
            compact_lyrics_act.setCheckable(True)
            compact_lyrics_act.setChecked(self._settings.get("compact_show_lyrics", False))
            compact_lyrics_act.toggled.connect(self._toggle_compact_lyrics)
            island_menu.addAction(compact_lyrics_act)

            # Responsive Theater Mode Toggle
            theater_act = QAction("Theater Player Mode 🎬 (Drag Edge / ⤢)", self)
            theater_act.triggered.connect(lambda: self._island.toggle_theater_mode() if self._island else None)
            island_menu.addAction(theater_act)

        # ── 3.5. Taskbar Style Submenu ──
        try:
            from taskbar_service import TaskbarService, TaskbarStyle
            tb_srv = TaskbarService.get_instance()
            tb_menu = menu.addMenu("Taskbar Style 🖥️")
            cur_tb = tb_srv.current_style
            tb_opts = [
                ("Transparent Clear Glass (Wallpaper) 🪟", TaskbarStyle.CLEAR),
                ("Frosted Fluent Acrylic Blur ❄️", TaskbarStyle.ACRYLIC),
                ("Aero Glass Blur 💎", TaskbarStyle.BLUR),
                ("OLED Stealth Pitch Black 🖤", TaskbarStyle.BLACK),
                ("Windows Standard Default 🪟", TaskbarStyle.DEFAULT),
            ]
            for label, s_key in tb_opts:
                tb_act = QAction(label, self)
                tb_act.setCheckable(True)
                tb_act.setChecked(cur_tb == s_key)
                tb_act.triggered.connect(lambda checked=False, sk=s_key: tb_srv.set_style(sk))
                tb_menu.addAction(tb_act)
        except Exception:
            pass

        # ── 4. Media notification & Companion Talk ──
        media_action = QAction("Media Player Controls 🎛️", self)
        media_action.triggered.connect(self._show_now_playing)
        menu.addAction(media_action)

        talk_action = QAction("Talk / Tips 💬", self)
        talk_action.triggered.connect(self._talk_action_triggered)
        menu.addAction(talk_action)

        # ── Spider Vision Scout (Hands-Free Autonomous Agent) ──
        spider_menu = menu.addMenu("Spider Vision Scout 🕷️👁️")
        scan_now_act = QAction("⚡ Scan Screen & Assist Now (Hands-Free)", self)
        scan_now_act.triggered.connect(self._trigger_spider_scan)
        spider_menu.addAction(scan_now_act)

        autopilot_act = QAction("🤖 Toggle Auto-Pilot (Hands-Off Mode)", self)
        autopilot_act.triggered.connect(self._toggle_spider_autopilot)
        spider_menu.addAction(autopilot_act)

        # ── 5. Pet Custom Actions Submenu ──
        actions_menu = menu.addMenu("Pet Actions 🎮")
        actions = [
            ("Music Dance 🎵", "music"),
            ("Water Dragon / Signature Skill ⚡🌊", "roar"),
            ("Snack / Train / Work 🍙💻", "work"),
            ("Lightbulb Idea 💡", "idea"),
            ("Happy Cheer ✨", "happy"),
            ("Shrug / Greet 👋", "shrug"),
            ("Acrobatic Leap / Jump ⚡", "jump"),
            ("Rest & Sleep 💤", "sleep"),
            ("Cry / Sad 😢", "cry"),
            ("Sit Down 🐾", "sit"),
            ("Walk Left ⬅️", "walk_left"),
            ("Walk Right ➡️", "walk_right"),
        ]
        for label, anim in actions:
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, a=anim: self._play_custom_action(a))
            actions_menu.addAction(act)

        actions_menu.addSeparator()
        climb_now_act = QAction("Climb onto Window 🪟🧗", self)
        climb_now_act.triggered.connect(self._climb_window_now)
        actions_menu.addAction(climb_now_act)

        # Care: needs, feeding, play & level
        care = self._care
        care_menu = menu.addMenu(f"Care 💖  (Lv {care.level})")
        status_act = QAction(care.status_line(), self)
        status_act.setEnabled(False)
        care_menu.addAction(status_act)
        xp_act = QAction(f"XP to next level: {care.level_progress() * 100:.0f}%", self)
        xp_act.setEnabled(False)
        care_menu.addAction(xp_act)
        care_menu.addSeparator()
        for key, (label, _, _) in SNACKS.items():
            feed_act = QAction(f"Feed {label}", self)
            feed_act.triggered.connect(lambda checked=False, k=key: self._care_feed(k))
            care_menu.addAction(feed_act)
        play_act = QAction("Play 🎾", self)
        play_act.triggered.connect(self._care_play)
        care_menu.addAction(play_act)
        nap_act = QAction("Tuck in for a nap 😴", self)
        nap_act.triggered.connect(self._care_nap)
        care_menu.addAction(nap_act)
        care_menu.addSeparator()
        remind_act = QAction("Remind me when my pet needs something 🔔", self)
        remind_act.setCheckable(True)
        remind_act.setChecked(bool(self._settings.get("care_reminders", True)))
        remind_act.toggled.connect(self._toggle_care_reminders)
        care_menu.addAction(remind_act)

        menu.addSeparator()

        # Follow cursor toggle
        follow_action = QAction("Follow Cursor 🎯 (or 5-Click)", self)
        follow_action.setCheckable(True)
        follow_action.setChecked(self._move.follow_cursor)
        follow_action.toggled.connect(self._toggle_follow_cursor)
        menu.addAction(follow_action)

        reactions_action = QAction("Smart Reactions 🧠 (battery, CPU, breaks)", self)
        reactions_action.setCheckable(True)
        reactions_action.setChecked(bool(self._settings.get("smart_reactions", True)))
        reactions_action.toggled.connect(self._toggle_smart_reactions)
        menu.addAction(reactions_action)

        perch_action = QAction("Climb on Windows 🪟", self)
        perch_action.setCheckable(True)
        perch_action.setChecked(self._move.surface_provider is not None)
        perch_action.toggled.connect(self._toggle_window_perching)
        menu.addAction(perch_action)

        beat_action = QAction("Dance to the Beat 🎶", self)
        beat_action.setCheckable(True)
        beat_action.setChecked(bool(self._settings.get("beat_dance", True)))
        beat_action.toggled.connect(lambda on: self._settings.set("beat_dance", bool(on), save_now=True))
        menu.addAction(beat_action)

        meet_action = QAction("Pet Interactions 🤝 (when pets meet)", self)
        meet_action.setCheckable(True)
        meet_action.setChecked(PetManager.instance().interactions_enabled)
        meet_action.toggled.connect(self._toggle_pet_interactions)
        menu.addAction(meet_action)

        pause_action = QAction("Pause ⏸️", self)
        pause_action.setCheckable(True)
        pause_action.setChecked(self._paused)
        pause_action.toggled.connect(self._toggle_pause)
        menu.addAction(pause_action)

        menu.addSeparator()

        wallpaper_action = QAction("Change Desktop Wallpaper… 🖼️", self)
        wallpaper_action.triggered.connect(self._change_wallpaper_action)
        menu.addAction(wallpaper_action)

        try:
            import live_wallpaper
            live_mgr = live_wallpaper.manager()
        except Exception:
            live_mgr = None
        if live_mgr is not None:
            live_mgr.populate_menu(menu.addMenu("Live Wallpaper 🎬"))
        try:
            import desktop_sections
            ds = desktop_sections.manager()
        except Exception:
            ds = None
        if ds is not None:
            ds.populate_menu(menu.addMenu("Desktop Sections 🗂️"))
        try:
            import game_mode
            gm = game_mode.manager()
        except Exception:
            gm = None
        if gm is not None:
            gm.populate_menu(menu.addMenu("Game Mode 🎮"))
        try:
            import clipboard_dropdown
            if clipboard_dropdown.panel() is not None:
                key = clipboard_dropdown.hotkey_label()
                clip_act = QAction(f"Clipboard History 📋{('  (' + key + ')') if key else ''}", self)
                clip_act.triggered.connect(clipboard_dropdown.open_history)
                menu.addAction(clip_act)
        except Exception:
            pass

        settings_action = QAction("Settings… ⚙️", self)
        settings_action.triggered.connect(self._open_settings)
        menu.addAction(settings_action)

        menu.addSeparator()

        # Dismiss / Exit options
        dismiss_this_act = QAction("Exit This Pet ❌", self)
        dismiss_this_act.triggered.connect(self._exit_this_pet_only)
        menu.addAction(dismiss_this_act)

        if len(PetManager.instance().pets) > 1:
            dismiss_others_act = QAction("Dismiss All Other Pets 🧹", self)
            dismiss_others_act.triggered.connect(lambda: PetManager.instance().dismiss_all_except(self))
            menu.addAction(dismiss_others_act)

        if self._island:
            exit_island_act = QAction("Exit Origin Island 🏝️❌", self)
            exit_island_act.triggered.connect(lambda: self._toggle_island(False))
            menu.addAction(exit_island_act)

        exit_action = QAction("Exit Pet & Origin Island 🛑", self)
        exit_action.triggered.connect(QApplication.quit)
        menu.addAction(exit_action)

        menu.exec(pos)

    def _change_wallpaper_action(self):
        try:
            from tools.wallpaper import pick_and_set_wallpaper
            path = pick_and_set_wallpaper(self)
            if path:
                self._bubble.show_message("New wallpaper looks amazing! 🖼️✨", self._move.x, self._move.y, self._pet_size, duration=3.5)
        except Exception as e:
            print(f"Error picking wallpaper: {e}")

    def _spawn_new_pet(self, pet_type: str):
        PetManager.instance().spawn_pet(pet_type, near_x=self._move.x, near_y=self._move.y)
        self._bubble.show_message(f"Spawned a new friend: {pet_type}! 🐾✨", self._move.x, self._move.y, self._pet_size, duration=3.0)

    def _spawn_random_pet(self):
        PetManager.instance().spawn_random_pet(near_x=self._move.x, near_y=self._move.y)
        self._bubble.show_message("Spawned a random pet companion! 🎲✨", self._move.x, self._move.y, self._pet_size, duration=3.0)

    def _exit_this_pet_only(self):
        """Closes only this pet window; keeps Origin Island alive if it is visible."""
        # Signal closeEvent NOT to close the island
        self._keep_island_on_close = True
        self._timer.stop()
        if self._jarvis_link:
            self._jarvis_link.close()
        self._bubble.hide()
        self._media_card.hide()
        PetManager.instance().unregister_pet(self)
        self.hide()
        self.deleteLater()
        # If no pets remain and island is gone too, quit the app
        remaining = [p for p in PetManager.instance().pets if p.isVisible()]
        island_alive = self._island and self._island.isVisible()
        if not remaining and not island_alive:
            QApplication.quit()

    def _add_island_extras_menu(self, island_menu):
        """Skins, visualizer, pet perch and multi-monitor options (roadmap #9, #21, #23, #25)."""
        isl = self._island
        if isl is None or not hasattr(isl, "set_skin"):
            return
        skin_menu = island_menu.addMenu("Island Skin ✨")
        for label, key in (("Default", "default"), ("Glass (acrylic)", "glass"), ("Neon glow", "neon"),
                           ("Pixel", "pixel"), ("Pet colours", "pet")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(isl.active_skin == key)
            act.triggered.connect(lambda _=False, k=key: isl.set_skin(k))
            skin_menu.addAction(act)

        viz_menu = island_menu.addMenu("Music Visualizer 🎶")
        cur = isl.visualizer_style()
        for key in isl.VIZ_STYLES:
            act = QAction(isl.VIZ_NAMES[key], self)
            act.setCheckable(True)
            act.setChecked(cur == key)
            act.triggered.connect(lambda _=False, k=key: isl.set_visualizer_style(k))
            viz_menu.addAction(act)

        mon_menu = island_menu.addMenu("Island on Monitors 🖥️")
        cur_mode = isl._visual_cfg("monitors", "mode", "primary")
        for label, key in (("Primary only", "primary"), ("All monitors", "all")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(cur_mode == key)
            act.triggered.connect(lambda _=False, k=key: isl.set_monitor_mode(k))
            mon_menu.addAction(act)

        if hasattr(isl, "populate_notification_menu"):
            isl.populate_notification_menu(island_menu.addMenu("Notifications in Island 🔔"))

        perch = QAction("Pet Sits on the Island 🪑", self)
        perch.setCheckable(True)
        perch.setChecked(isl.pet_is_perched())
        perch.toggled.connect(lambda on: isl.set_pet_perched(bool(on)))
        island_menu.addAction(perch)

        karaoke = QAction("Karaoke Lyrics Overlay 🎤 (K)", self)
        karaoke.setCheckable(True)
        karaoke.setChecked(bool(getattr(isl, "_karaoke_enabled", False)))
        karaoke.toggled.connect(lambda on: isl.toggle_karaoke_mode(bool(on)))
        island_menu.addAction(karaoke)

    def _toggle_island(self, enable: bool):
        if not self._island:
            return
        self._settings.enable_island = enable
        self._settings.save()
        if enable:
            self._island.show()
            self._bubble.show_message("OriginOS Dynamic Island Enabled! 🏝️✨", self._move.x, self._move.y, self._pet_size, duration=3.0)
        else:
            self._island.hide()
            if self.isVisible():
                self._bubble.show_message("Dynamic Island Hidden 🏝️", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif len([p for p in PetManager.instance().pets if p.isVisible()]) == 0:
                QApplication.quit()

    def _select_island_theme(self, theme_key: str):
        if not self._island:
            return
        self._settings.island_style = theme_key
        self._settings.save()
        self._island.set_island_style(theme_key)
        self._bubble.show_message(f"Dynamic Island Theme: {theme_key} 🎨", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_island_ambient_style(self, ambient_key: str):
        if not self._island:
            return
        self._settings.island_ambient_style = ambient_key
        self._settings.save()
        self._island.set_ambient_style(ambient_key)
        self._bubble.show_message(f"Ambient Light: {ambient_key} 🌟", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_island_position(self, pos_key: str):
        if not self._island:
            return
        self._settings.island_position = pos_key
        self._settings.save()
        self._island.set_island_position(pos_key)
        self._bubble.show_message(f"Dynamic Island Position: {pos_key} 📍", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_wave_style(self, style_key: str):
        if not self._island:
            return
        self._settings.set("wave_style", style_key, save_now=True)
        self._island.set_wave_style(style_key)
        self._bubble.show_message(f"Wave Style: {style_key.capitalize()} 🌊", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_compact_status(self, mode_key: str):
        if not self._island:
            return
        self._settings.set("compact_idle_mode", mode_key, save_now=True)
        self._island.set_compact_idle_mode(mode_key)
        self._bubble.show_message(f"Compact Status: {mode_key.capitalize()} 📍", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_accent_theme(self, theme_key: str):
        if not self._island:
            return
        self._settings.set("accent_theme", theme_key, save_now=True)
        self._island.set_accent_theme(theme_key)
        self._bubble.show_message(f"Accent Color: {theme_key.capitalize()} 💎", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _select_island_opacity(self, opacity: int):
        if not self._island:
            return
        self._settings.set("background_opacity", opacity, save_now=True)
        self._island.set_background_opacity(opacity)
        self._bubble.show_message(f"Island Opacity: {opacity}% 🫧", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _toggle_compact_lyrics(self, enable: bool):
        if not self._island:
            return
        self._settings.set("compact_show_lyrics", enable, save_now=True)
        self._island.toggle_lyrics_view(enable)
        txt = "Notch: Showing Lyrics 🎵" if enable else "Notch: Showing Track Details 🎶"
        self._bubble.show_message(txt, self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _show_now_playing(self):
        song = self._activity._detect_song() or "Playing Audio / Media"
        self._media_card.show_card(song, self._move.x, self._move.y, self._pet_size, duration=8.0)
        self._move.trigger_music()
        self._anim.set_state("music")
        if self._island and self._island.isVisible():
            self._island.expand_to_state(1)

    def _talk_action_triggered(self):
        msg = self._activity.get_context_message()
        self._bubble.show_message(msg, self._move.x, self._move.y, self._pet_size, duration=4.0)
        self._anim.set_state("happy")

    def _play_custom_action(self, action_name: str):
        self._move.trigger_action(action_name)
        self._anim.set_state(action_name)
        pet = self._anim.pet_type
        if action_name == "music":
            song = self._activity._detect_song() or "Grooving to the music!"
            self._media_card.show_card(song, self._move.x, self._move.y, self._pet_size, duration=8.0)
        elif action_name == "idea":
            self._bubble.show_message("I've got a great idea! 💡", self._move.x, self._move.y, self._pet_size, duration=3.5)
        elif action_name == "happy":
            self._bubble.show_message("Yay! Feeling wonderful! ✨💖", self._move.x, self._move.y, self._pet_size, duration=3.0)
        elif action_name == "shrug":
            self._bubble.show_message("Hey there! How's your day going? 👋", self._move.x, self._move.y, self._pet_size, duration=3.0)
        elif action_name == "cry":
            self._bubble.show_message("Uwahh... feeling a bit emotional... 😢", self._move.x, self._move.y, self._pet_size, duration=3.0)
        elif action_name == "sit":
            self._bubble.show_message("Taking a cozy little seat right here! 🐾", self._move.x, self._move.y, self._pet_size, duration=3.0)
        elif action_name == "walk_left":
            self._bubble.show_message("Strolling to the left! ⬅️", self._move.x, self._move.y, self._pet_size, duration=2.5)
        elif action_name == "walk_right":
            self._bubble.show_message("Strolling to the right! ➡️", self._move.x, self._move.y, self._pet_size, duration=2.5)
        elif action_name == "roar":
            if pet == "batman_cat":
                self._bubble.show_message("HISS! Feline Shadows Unleashed! 🦇🐱⚡\nProtecting Gotham in the night!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "drip_cat":
                self._bubble.show_message("GOLD DRIP MEOW! 🕶️🪙✨\nToo stylish for this desktop!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "gamer_cat":
                self._bubble.show_message("VICTORY ROYALE NYAA~! 🎧🌸🎮\nChat is going wild in the stream!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "cyber_cat":
                self._bubble.show_message("NEON OVERDRIVE! ⚡🕶️💾\nCyberpunk firewalls bypassed!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "explorer_cat":
                self._bubble.show_message("EXPEDITION DISCOVERY! 🎒📖🗺️\nNew secrets found in the ancient lore!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "nezuko":
                self._bubble.show_message("Exploding Blood Demon Art: Pyrokinesis! 🌸🔥\nPink lotus flames burst forth!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "zenitsu":
                self._bubble.show_message("Thunder Breathing First Form: THUNDERCLAP AND FLASH! ⚡⚡\nSixfold godspeed strike!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "inosuke":
                self._bubble.show_message("Beast Breathing Fifth Fang: CRAZY CUTTING! 🐗⚔️\nPIG ASSAULT! PIG ASSAULT!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "akaza":
                self._bubble.show_message("Destructive Death: COMPASS NEEDLE! ❄️🥋\nAir Type Annihilation Shockwaves!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "tanjiro":
                self._bubble.show_message("Water Breathing 10th Form: Constant Flux! 🌊🐉⚔️\n(Water Dragon Unleashed!)", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "rengoku":
                self._bubble.show_message("Flame Breathing Ninth Form: RENGOKU! 🔥⚔️\nSet your heart ablaze!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "gojo":
                self._bubble.show_message("Hollow Technique: PURPLE! 🤞🟣✨\nThroughout Heaven and Earth, I alone am the honored one.", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "naruto":
                self._bubble.show_message("RASENGAN! 🌀🦊⚡\nBelieve it! Dattebayo!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "luffy":
                self._bubble.show_message("GEAR 5! GOMU GOMU NO BAJRANG GUN! 👒⚡😂\nShishishi! Total freedom!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "ironman":
                self._bubble.show_message("Maximum Pulse Repulsor Blast! 🤖🔵⚡\nJARVIS, target locked!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "deadpool":
                self._bubble.show_message("MAXIMUM EFFORT! ⚔️🔴🌮\nBreaking the fourth wall on your desktop!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "pikachu":
                self._bubble.show_message("PIKA-CHUUUUU! ⚡⚡💛\n100,000 Volt Thunderbolt!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "toothless" or pet == "shadow_dragon":
                self._bubble.show_message("SHADOW PLASMA BLAST! 🐉💜⚡\n*Happy dragon roar!*", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "astro_bot":
                self._bubble.show_message("ASTRO SPIN BOOST! 🤖💙✨\nAll circuits energized!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "shiba_samurai":
                self._bubble.show_message("BORK-SHIDO SLASH! 🐕⚔️🔥\nMuch honor! Very samurai!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "goth_girl":
                self._bubble.show_message("Dark Butterfly Swarm Magic! 🦋✨🔮\nIlluminating the twilight sky...", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "dragon":
                self._bubble.show_message("ROAAAR! 🔥🐉\nInferno Dragon Fire Breath!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "batman":
                self._bubble.show_message("I AM THE NIGHT! 🦇", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "goku":
                self._bubble.show_message("KAMEHAMEHA! 💥🥋\nFull Power Ki Blast!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "venom":
                self._bubble.show_message("WE ARE VENOM! 🕷️⚡\nScreeching Symbiote Roar!", self._move.x, self._move.y, self._pet_size, duration=4.0)
            elif pet == "spiderman":
                self._bubble.show_message("THWIP! Web-Shooter Barrage! 🕸️⚡\nYour friendly neighborhood Spider-Man is on duty!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            elif pet == "ghost_spider":
                self._bubble.show_message("WEB BURST! 🕸️🌸✨\nGhost-Spider web-line swing barrage!", self._move.x, self._move.y, self._pet_size, duration=4.5)
            else:
                self._bubble.show_message("ROAAAR! 🦁⚡", self._move.x, self._move.y, self._pet_size, duration=3.0)
        elif action_name == "work":
            if pet == "batman_cat":
                self._bubble.show_message("Studying Batcomputer security footage! 💻🦇", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "drip_cat":
                self._bubble.show_message("Coding like a boss on laptop! 💻🕶️☕\nGood Code = Good Day!", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "gamer_cat":
                self._bubble.show_message("Streaming on pink laptop with sweet boba tea! 💻🎧🧋🌸", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "cyber_cat":
                self._bubble.show_message("Hacking cyberspace with neon energy boost! 💻⚡🔋", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "explorer_cat":
                self._bubble.show_message("Studying ancient lore books with warm tea! 📖🎒☕\nStay Pawsitive!", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "nezuko":
                self._bubble.show_message("Mmh mmh! 🌸 Tiny Nezuko happy dance!", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "zenitsu":
                self._bubble.show_message("Training lightning quick reflexes! ⚡🌾", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "inosuke":
                self._bubble.show_message("Sharpening dual jagged Nichirin katanas! 🐗⚔️", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "akaza":
                self._bubble.show_message("Demon martial arts stance training! 🥋❄️", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "tanjiro":
                self._bubble.show_message("Delicious onigiri rice ball snack! 🍙✨\nRegaining stamina for demon slaying!", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "goth_girl":
                self._bubble.show_message("Studying my ancient gothic grimoire... 📖✨", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "dragon":
                self._bubble.show_message("Guarding my hoard of gold & crystal eggs! 🪙💎", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "jcb":
                self._bubble.show_message("Digging & scooping gravel! ⛏️🚜", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "goku":
                self._bubble.show_message("Devouring a feast after training! 🍜🍗", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "venom":
                self._bubble.show_message("Symbiote flexing muscles! 💪🖤", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "spiderman":
                self._bubble.show_message("Hacking into Stark Web-Tech mainframe! 💻🕷️⚡", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "ghost_spider":
                self._bubble.show_message("Coordinating missions with Spider-Bot! 🕷️🤖✨", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "spider_bot":
                self._bubble.show_message("Holographic Vision Active! 🕷️⚡\nScanning desktop tasks...", self._move.x, self._move.y, self._pet_size, duration=3.5)
            else:
                self._bubble.show_message("Working on my holo-pad! 💻", self._move.x, self._move.y, self._pet_size, duration=3.5)
        elif action_name == "jump":
            if pet == "batman_cat":
                self._bubble.show_message("Stealthy gargoyle prowl! 🦇🐱✨", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet in ["drip_cat", "gamer_cat", "cyber_cat", "explorer_cat"]:
                self._bubble.show_message("Acrobatic feline leap! 🐾✨", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "inosuke":
                self._bubble.show_message("Beast acrobatic flip! 🐗💨", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "zenitsu":
                self._bubble.show_message("Lightning dash leap! ⚡🌾", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "tanjiro":
                self._bubble.show_message("Total Concentration Breathing Leap! ⚡🗡️", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "goth_girl":
                self._bubble.show_message("Gliding gracefully with my gothic parasol! ☂️🦋", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "dragon":
                self._bubble.show_message("Soaring into flight! 🦅⚡", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "goku":
                self._bubble.show_message("Flying on Flying Nimbus! ☁️✨", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "spiderman":
                self._bubble.show_message("Acrobatic web-swing leap through the skyline! 🕸️🏙️✨", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "ghost_spider":
                self._bubble.show_message("Gliding on web-wings through the sky! 🕸️🌸✨", self._move.x, self._move.y, self._pet_size, duration=3.0)
            else:
                self._bubble.show_message("Leaping high! 🦘✨", self._move.x, self._move.y, self._pet_size, duration=2.5)
        elif action_name == "sleep":
            if pet == "drip_cat":
                self._bubble.show_message("Curled up cat nap on black plush cushion... 💤🕶️🐟", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "gamer_cat":
                self._bubble.show_message("Cozy nap on pink cushion dreaming of fish snacks... 💤🎧🌸", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "cyber_cat":
                self._bubble.show_message("Recharging in sleep mode on neon bed... 💤⚡🕶️", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "explorer_cat":
                self._bubble.show_message("Resting peacefully on cozy green campsite cushion... 💤🎒📖", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "nezuko":
                self._bubble.show_message("Curling up peacefully inside the wooden travel box... 💤📦🌸", self._move.x, self._move.y, self._pet_size, duration=3.5)
            elif pet == "tanjiro":
                self._bubble.show_message("Resting peacefully by Nezuko's wooden box... 💤📦", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "batman_cat":
                self._bubble.show_message("Sleeping in the shadow of Wayne Manor... 💤🦇", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "goth_girl":
                self._bubble.show_message("Resting peacefully in the dark sanctuary... 💤🖤", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "dragon":
                self._bubble.show_message("Resting in the dragon's lair... 💤", self._move.x, self._move.y, self._pet_size, duration=2.5)
            elif pet == "spiderman":
                self._bubble.show_message("Hanging upside down in a cozy web cocoon... 💤🕸️", self._move.x, self._move.y, self._pet_size, duration=3.0)
            elif pet == "ghost_spider":
                self._bubble.show_message("Hanging upside down in a cozy pink web hammock... 💤🕸️🌸", self._move.x, self._move.y, self._pet_size, duration=3.0)
            else:
                self._bubble.show_message("Taking a peaceful nap... 💤", self._move.x, self._move.y, self._pet_size, duration=2.5)

    def _open_pet_packs_folder(self):
        """Pet packs live in assets/sprites/<name>/ (idle.png + pet.json)."""
        try:
            os.startfile(str(SPRITE_DIR))
        except Exception:
            pass
        self._say("Drop a folder with idle.png + pet.json here,\nthen restart me to meet your new pet! 🐾", 5.0)

    def _select_pet(self, pet_key: str):
        if self._anim.pet_type == pet_key:
            return
        self._anim.set_pet(pet_key)
        self._settings.selected_pet = pet_key
        self._settings.save()
        self._current_pixmap, _ = self._anim.tick(self._pet_size)
        self.update()
        
        pet_names = {
            "drip_cat": "Streetwear Drip Cat 🕶️🪙",
            "gamer_cat": "Gamer Kawaii Cat 🎧🌸",
            "cyber_cat": "Cyberpunk Neon Cat ⚡🕶️",
            "explorer_cat": "Explorer Cozy Cat 🎒📖",
            "batman_cat": "Batman Cat 🦇🐱",
            "nezuko": "Nezuko Kamado 🌸",
            "zenitsu": "Zenitsu Agatsuma ⚡",
            "inosuke": "Inosuke Hashibira 🐗",
            "akaza": "Akaza (Upper Moon 3) ❄️",
            "tanjiro": "Tanjiro Kamado ⚔️",
            "rengoku": "Kyojuro Rengoku 🔥⚔️",
            "gojo": "Gojo Satoru 🤞✨",
            "naruto": "Naruto Uzumaki 🦊🍥",
            "luffy": "Luffy (Gear 5) 👒⚡",
            "ironman": "Iron Man (Mark 85) 🤖🔴",
            "pikachu": "Pikachu ⚡💛",
            "astro_bot": "Astro Bot 🤖💙",
            "goth_girl": "Gothic Butterfly 🦋",
            "alien": "Alien Pet 👽",
            "anime_girl": "Anime Girl 🌸",
            "batman": "Batman 🦇",
            "jcb": "JCB Digger 🚜",
            "dragon": "Mythical Dragon 🐉",
            "goku": "Kid Goku 🥋",
            "venom": "Venom 🕷️",
            "spiderman": "Spider-Man 🕷️🕸️",
            "ghost_spider": "Ghost-Spider 🕷️🌸",
            "drip_boy": "Allu (Drip Boy) 🕶️👟",
            "spider_bot": "Spider-Bot Drone 🕷️🤖",
        }
        pet_name = pet_names.get(pet_key, "Pet")
        if pet_key == "drip_cat":
            self._bubble.show_message("Meow with drip! 🕶️✨\nCheck the gold chain, homie! 🪙", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "gamer_cat":
            self._bubble.show_message("Nyaa~! 🎧🌸\nGamer Cat ready for the livestream! 🎮✨", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "cyber_cat":
            self._bubble.show_message("Neon systems online! ⚡🕶️\nCyber Cat hacking into the mainframe! 💻✨", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "explorer_cat":
            self._bubble.show_message("Adventure awaits! 🎒🗺️\nCozy Explorer Cat ready for journey & books! 📖✨", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "batman_cat":
            self._bubble.show_message("Meow! I am the Cat Knight of Gotham! 🦇🐱\nProtecting your desktop from the shadows!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "nezuko":
            self._bubble.show_message("Mmh mmh! 🌸✨\nNezuko is here to keep you company and brighten your day!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "zenitsu":
            self._bubble.show_message("AAAAHHH! Thunderclap and Flash! ⚡💥\nZenitsu reporting for duty!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "inosuke":
            self._bubble.show_message("PIG ASSAULT! 🐗💨\nLord Inosuke has arrived! Watch my legendary acrobatics!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "akaza":
            self._bubble.show_message("Destructive Death: Compass Needle! ❄️🥋\nLet us hone our martial prowess together!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "tanjiro":
            self._bubble.show_message("Kamado Tanjiro desu! ⚔️🔥\nI will protect you with Water & Sun Breathing!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "rengoku":
            self._bubble.show_message("UMAI! 🔥⚔️\nKyojuro Rengoku, Flame Hashira, reporting for duty!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "gojo":
            self._bubble.show_message("Yo! Gojo Satoru here! 🤞✨\nLimitless & Six Eyes active—nothing can touch your desktop!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "naruto":
            self._bubble.show_message("Hey! I'm Naruto Uzumaki! 🦊🍥\nFuture Hokage on your desktop—dattebayo!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "luffy":
            self._bubble.show_message("Shishishi! Gear 5 Luffy is here! 👒⚡\nLet's have fun on your desktop!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "ironman":
            self._bubble.show_message("Mark 85 online! 🤖🔴\nJARVIS and I have your desktop covered!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "deadpool":
            self._bubble.show_message("Hey! Nice desktop you got here! ⚔️🔴\nGot any chimichangas?", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "pikachu":
            self._bubble.show_message("Pika-Pi! ⚡💛\nPikachu is ready to spark up your day!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "toothless" or pet_key == "shadow_dragon":
            self._bubble.show_message("Rrr-purr! 🐉🖤\nShadow Dragon has landed!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "astro_bot":
            self._bubble.show_message("Beep-boop! 🤖💙\nAstro Bot ready for desktop adventures!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "shiba_samurai":
            self._bubble.show_message("Woof! Samurai Shiba reporting! 🐕⚔️\nGuarding your screen with honor!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "goth_girl":
            self._bubble.show_message("Hello... I'm your Gothic Butterfly pet 🦋🖤\nLet me flutter alongside you in the shadows...", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "batman":
            self._bubble.show_message("I am vengeance. I am the night.\nI am Batman! 🦇", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "jcb":
            self._bubble.show_message("Vroom Vroom! 🚜💨\nJCB Digger ready for heavy work! ⛏️", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "dragon":
            self._bubble.show_message("I awaken! 🐉⚡\nThe Winged Dragon takes flight!", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "goku":
            self._bubble.show_message("Hey, it's me, Goku! 🥋✨\nLet's train and find the Dragon Balls! 🐉", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "venom":
            self._bubble.show_message("WE ARE VENOM! 🕷️🖤\nTime to hunt some snacks!", self._move.x, self._move.y, self._pet_size, duration=4.0)
        elif pet_key == "spiderman":
            self._bubble.show_message("THWIP! 🕸️ Your friendly neighborhood Spider-Man is here!\nReady to swing across your desktop! 🕷️🏙️", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "ghost_spider":
            self._bubble.show_message("Hey there! I'm Ghost-Spider! 🕷️🌸\nReady to rock and swing into action!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        elif pet_key == "drip_boy":
            self._bubble.show_message("Yo! Allu in the house! 🕶️👟✨\nReady to chill, code & skate on your desktop!", self._move.x, self._move.y, self._pet_size, duration=4.5)
        else:
            self._bubble.show_message(f"Switched to {pet_name}!\nHello there! ✨", self._move.x, self._move.y, self._pet_size, duration=3.5)
        self._anim.set_state("happy")

    def _toggle_follow_cursor(self, checked: bool):
        self._move.follow_cursor = checked
        self._settings.follow_cursor = checked
        self._settings.save()
        if checked:
            self._bubble.show_message("🎯 Cursor Following: ON!", self._move.x, self._move.y, self._pet_size, duration=3.0)
        else:
            self._bubble.show_message("🐾 Cursor Following: OFF!", self._move.x, self._move.y, self._pet_size, duration=3.0)

    def _toggle_pause(self, checked: bool):
        self._paused = checked
        if checked:
            self._move.pause()
            self._bubble.show_message("Paused ⏸️", self._move.x, self._move.y, self._pet_size, duration=2.0)
        else:
            self._move.resume()
            self._bubble.show_message("Resumed ▶️", self._move.x, self._move.y, self._pet_size, duration=2.0)

    def _open_settings(self):
        dlg = SettingsDialog(self._settings, parent=None)
        dlg.settings_changed.connect(self._apply_settings)
        dlg.finished.connect(lambda _res: self._apply_settings(self._settings))
        dlg.exec()

    def _apply_settings(self, s: Settings):
        if hasattr(s, "selected_pet") and s.selected_pet:
            # Switch character on primary pet or if only single pet exists
            if not getattr(self, "is_secondary", False) or len(PetManager.instance().pets) <= 1:
                if self._anim.pet_type != s.selected_pet:
                    self._select_pet(s.selected_pet)
        if hasattr(s, "pet_size") and s.pet_size:
            self._pet_size = s.pet_size
            self.resize(s.pet_size, s.pet_size)
            self._move.set_position(self._move.x, self._move.y, self._pet_size)
        self._anim.set_fps(s.animation_fps)
        self._move.walk_speed = s.walk_speed
        self._move.follow_cursor = s.follow_cursor
        self._media_card.set_card_style(s.card_style)
        self._current_pixmap, _ = self._anim.tick(self._pet_size)
        self.update()
        
        # OriginOS Dynamic Island settings
        if self._island:
            if s.get("enable_island", True):
                self._island.set_island_style(s.get("island_style", "originos_dark"))
                self._island.set_ambient_style(s.get("island_ambient_style", "adaptive_album"))
                self._island.set_island_position(s.get("island_position", "top_notch"))
                if hasattr(s, "weather_location") and s.weather_location:
                    self._island.set_weather_location(s.weather_location)
                if s.get("island_eye_color"):
                    col = parse_rgba_color(s.get("island_eye_color"))
                    if col.isValid():
                        self._island.set_custom_eye_color(col)
                if s.get("wave_style"):
                    self._island.set_wave_style(s.get("wave_style"))
                if s.get("compact_idle_mode"):
                    self._island.set_compact_idle_mode(s.get("compact_idle_mode"))
                if s.get("accent_theme"):
                    self._island.set_accent_theme(s.get("accent_theme"))
                self._island.update()
                self._island.show()
            else:
                self._island.hide()

        startup.sync_startup(s.start_with_windows)

    # ── Spider Vision Scout Integration ───────────────────────────────────────

    def _trigger_spider_scan(self):
        """Deploy Spider Scout to scan screen and perform tasks hands-free."""
        import threading
        try:
            from jarvis.control.spider_scout import SpiderScout
        except ImportError:
            import sys
            from pathlib import Path
            sys.path.insert(0, str(Path(__file__).parent / "jarvis"))
            from control.spider_scout import SpiderScout

        # Switch to spider_bot if not already selected
        if self._anim.pet_type != "spider_bot":
            self._select_pet("spider_bot")

        self._move.trigger_work()
        self._anim.set_state("work")
        self._bubble.show_message("🕷️ Holographic Scan Activated!\nAnalyzing screen tasks...", self._move.x, self._move.y, self._pet_size, duration=4.0)

        def _run():
            scout = SpiderScout.instance()
            scout.set_callbacks(
                status_fn=lambda msg: None,
                speak_fn=None,
                pet_anim_fn=lambda anim: self._play_custom_action(anim if anim != "scan" else "work")
            )
            res = scout.scan_once_and_act("Assist user with current on-screen task hands-free")
            self._bubble.show_message(f"Spider: {res[:80]}", self._move.x, self._move.y, self._pet_size, duration=5.0)

        threading.Thread(target=_run, daemon=True).start()

    def _toggle_spider_autopilot(self):
        """Toggle continuous hands-free co-pilot mode."""
        try:
            from jarvis.control.spider_scout import SpiderScout
        except ImportError:
            import sys
            from pathlib import Path
            sys.path.insert(0, str(Path(__file__).parent / "jarvis"))
            from control.spider_scout import SpiderScout

        scout = SpiderScout.instance()

        if self._anim.pet_type != "spider_bot":
            self._select_pet("spider_bot")

        if scout.is_active:
            scout.stop_scout()
            self._anim.set_state("idle")
            self._bubble.show_message("🛑 Auto-Pilot Disengaged.", self._move.x, self._move.y, self._pet_size, duration=3.0)
        else:
            self._move.trigger_work()
            self._anim.set_state("work")
            self._bubble.show_message("🤖 Autonomous Auto-Pilot Engaged!\nMove mouse to corner to abort.", self._move.x, self._move.y, self._pet_size, duration=5.0)
            scout.set_callbacks(
                status_fn=None,
                speak_fn=None,
                pet_anim_fn=lambda anim: self._play_custom_action(anim if anim != "scan" else "work")
            )
            scout.start_scout("Assist user with current on-screen workflow")

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def closeEvent(self, event):
        care_store().save()
        PetManager.instance().unregister_pet(self)
        self._timer.stop()
        self._bubble.close()
        if self._jarvis_link:
            self._jarvis_link.close()
        self._media_card.close()
        # Only close island when this is a full app quit, not a pet-only exit
        if self._island and not getattr(self, "_keep_island_on_close", False):
            self._island.close()
        event.accept()

        if len(PetManager.instance().pets) == 0:
            island_alive = self._island and self._island.isVisible()
            if not island_alive:
                QApplication.quit()


# Alias for clean naming
PetWindow = LionWindow
