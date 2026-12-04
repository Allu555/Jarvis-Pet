"""
In-process event bus between the Origin Island and the pets.

The island and the pets live in the same Qt process (the primary pet owns the
island), so a single QObject signal is enough:

    from island_events import island_bus
    island_bus().event.connect(lambda kind, text: ...)
    island_bus().emit("focus_done", "25 minute focus session")

Kinds: focus_start, focus_end, focus_done, download_done, copy_done, notification,
calendar_soon, todo_done.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Signal


class IslandEvents(QObject):
    event = Signal(str, str)

    def emit(self, kind: str, text: str = ""):
        self.event.emit(kind, text)


_bus: Optional[IslandEvents] = None


def island_bus() -> IslandEvents:
    global _bus
    if _bus is None:
        _bus = IslandEvents()
    return _bus
