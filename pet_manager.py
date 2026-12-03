import random
from typing import List, Optional, TYPE_CHECKING
from PySide6.QtCore import QObject, QTimer

from interactions import InteractionDirector

if TYPE_CHECKING:
    from lion import LionWindow


class PetManager(QObject):
    """Central manager for tracking and spawning multiple pets on desktop."""

    _instance: Optional["PetManager"] = None

    @classmethod
    def instance(cls) -> "PetManager":
        if cls._instance is None:
            cls._instance = PetManager()
        return cls._instance

    def __init__(self):
        super().__init__()
        self.pets: List["LionWindow"] = []
        self.interactions_enabled = True
        self._director = InteractionDirector(
            schedule=lambda delay, fn: QTimer.singleShot(int(delay * 1000), fn)
        )
        self._meet_timer: Optional[QTimer] = None
        self._focus_quiet = False
        from island_events import island_bus
        island_bus().event.connect(self._on_island_event)

    def _on_island_event(self, kind: str, _text: str):
        if kind == "focus_start":
            self._focus_quiet = True
        elif kind in ("focus_end", "focus_done"):
            self._focus_quiet = False

    def register_pet(self, pet: "LionWindow"):
        if pet not in self.pets:
            self.pets.append(pet)
        if self._meet_timer is None:
            self._meet_timer = QTimer(self)
            self._meet_timer.timeout.connect(self._check_meetings)
            self._meet_timer.start(500)

    def _check_meetings(self):
        if self.interactions_enabled and not self._focus_quiet and len(self.pets) >= 2:
            self._director.check(list(self.pets))

    def unregister_pet(self, pet: "LionWindow"):
        if pet in self.pets:
            self.pets.remove(pet)

    def spawn_pet(self, pet_type: str, near_x: Optional[int] = None, near_y: Optional[int] = None) -> "LionWindow":
        """Spawns a new pet instance on desktop."""
        from lion import LionWindow
        from settings import Settings

        new_settings = Settings()
        new_settings.selected_pet = pet_type
        # Only the primary pet manages the island
        new_settings.set("enable_island", False)

        new_pet = LionWindow(new_settings, is_secondary=True)

        if near_x is not None and near_y is not None:
            ox = random.choice([-140, 140])
            new_pet.set_pos(max(50, near_x + ox), near_y)

        new_pet.show()
        return new_pet

    def spawn_random_pet(self, near_x: Optional[int] = None, near_y: Optional[int] = None) -> "LionWindow":
        from animation import PET_TYPES
        choice = random.choice(list(PET_TYPES.keys()))
        return self.spawn_pet(choice, near_x=near_x, near_y=near_y)

    def dismiss_all_except(self, keep_pet: "LionWindow"):
        """Dismisses all pets except the specified one."""
        to_close = [p for p in self.pets if p != keep_pet]
        for p in to_close:
            p.close()
