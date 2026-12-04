"""
System tray icon for PixelPet.

Left-click finds your pets (brings them back on screen if they wandered off a
monitor that was unplugged). The menu has the everyday controls so nothing
needs a right-click on a moving pet.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


class PetTray(QSystemTrayIcon):
    def __init__(self, primary, icon: QIcon, parent=None):
        super().__init__(icon, parent)
        self._primary = primary
        self._menu = QMenu()
        self._menu.aboutToShow.connect(self._rebuild_menu)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self._rebuild_menu()
        self._tip_timer = QTimer(self)
        self._tip_timer.timeout.connect(self._refresh_tooltip)
        self._tip_timer.start(30000)
        self._refresh_tooltip()

    # ── helpers ──────────────────────────────────────────────────────────────

    def _pets(self):
        from pet_manager import PetManager
        return [p for p in PetManager.instance().pets if p.isVisible()]

    def _island(self):
        return getattr(self._primary, "_island", None)

    def _refresh_tooltip(self):
        tip = "PixelPet"
        try:
            from animation import PET_TYPES
            care = self._primary._care
            name = PET_TYPES.get(self._primary._anim.pet_type, self._primary._anim.pet_type)
            tip = f"PixelPet · {name} · Lv {care.level} ({care.mood()})"
        except Exception:
            pass
        self.setToolTip(tip[:120])

    # ── actions ──────────────────────────────────────────────────────────────

    def find_pets(self):
        """Bring every pet to the front; rescue any that are off all screens."""
        screen = QGuiApplication.primaryScreen().availableGeometry()
        for i, pet in enumerate(self._pets()):
            center = QPoint(pet.x() + pet.width() // 2, pet.y() + pet.height() // 2)
            if QGuiApplication.screenAt(center) is None:
                x = screen.center().x() - pet.width() // 2 + (i % 5 - 2) * (pet.width() + 10)
                y = screen.bottom() - pet.height()
                pet.set_pos(max(screen.left(), x), y)
            pet.raise_()
            try:
                pet._move.hold_action("jump", 1.0)
                pet._say("Here I am! 👋", 2.0)
            except Exception:
                pass

    def _set_paused(self, paused: bool):
        for pet in self._pets():
            if pet._paused != paused:
                pet._toggle_pause(paused)

    def _rebuild_menu(self):
        m = self._menu
        m.clear()
        pets = self._pets()

        find = QAction("🔎 Find My Pets", m)
        find.triggered.connect(self.find_pets)
        m.addAction(find)

        paused = bool(pets) and all(p._paused for p in pets)
        pause = QAction("Pause All Pets ⏸️", m)
        pause.setCheckable(True)
        pause.setChecked(paused)
        pause.toggled.connect(self._set_paused)
        m.addAction(pause)

        spawn = QAction("Spawn a Random Pet 🎲", m)
        spawn.triggered.connect(lambda: self._primary._spawn_random_pet())
        m.addAction(spawn)

        island = self._island()
        if island is not None:
            m.addSeparator()
            show_isl = QAction("Show Origin Island 🏝️", m)
            show_isl.setCheckable(True)
            show_isl.setChecked(island.isVisible())
            show_isl.toggled.connect(lambda on: self._primary._toggle_island(bool(on)))
            m.addAction(show_isl)
            focus = getattr(island, "_focus", None)
            if focus is not None and focus.active:
                what = "Break" if focus.in_break else "Focus"
                if focus.pomodoro:
                    skip = QAction(f"Skip {what} ⏭ (round {focus.round} of {focus.plan['rounds']})", m)
                    skip.triggered.connect(island.focus_skip)
                    m.addAction(skip)
                stop = QAction(f"Stop {'Pomodoro' if focus.pomodoro else 'Focus'} ({focus.remaining_text()} left)", m)
                stop.triggered.connect(island.focus_stop)
                m.addAction(stop)
            elif focus is not None:
                f25 = QAction("Focus for 25 minutes 🎯", m)
                f25.triggered.connect(lambda: island.focus_start(25))
                m.addAction(f25)
                if hasattr(island, "focus_pomodoro"):
                    pomo = QAction("Pomodoro 🍅 (25 min focus · 5 min break × 4)", m)
                    pomo.triggered.connect(island.focus_pomodoro)
                    m.addAction(pomo)
            if hasattr(island, "populate_notification_menu"):
                island.populate_notification_menu(m.addMenu("Notifications in Island 🔔"))

        m.addSeparator()
        try:
            import desktop_widgets
            dw = desktop_widgets.manager()
        except Exception:
            dw = None
        if dw is not None:
            lock = QAction("Show Lock Clock 🕒", m)
            lock.triggered.connect(dw.show_lock_clock)
            m.addAction(lock)
            dw.populate_menu(m.addMenu("Desktop Widgets 🧩"))
        try:
            import live_wallpaper
            lw = live_wallpaper.manager()
        except Exception:
            lw = None
        if lw is not None:
            lw.populate_menu(m.addMenu("Live Wallpaper 🎬"))
        try:
            import desktop_sections
            ds = desktop_sections.manager()
        except Exception:
            ds = None
        if ds is not None:
            ds.populate_menu(m.addMenu("Desktop Sections 🗂️"))
        try:
            import game_mode
            gm = game_mode.manager()
        except Exception:
            gm = None
        if gm is not None:
            gm.populate_menu(m.addMenu("Game Mode 🎮"))
        try:
            import ad_blocker
            ab = ad_blocker.manager()
        except Exception:
            ab = None
        if ab is not None:
            ab.attach_island(self._island(), self)
            ab.populate_menu(m.addMenu("Ad Blocker 🛡️"))
        try:
            import clipboard_dropdown
            if clipboard_dropdown.panel() is not None:
                key = clipboard_dropdown.hotkey_label()
                clip = QAction(f"Clipboard History 📋{('  (' + key + ')') if key else ''}", m)
                clip.triggered.connect(clipboard_dropdown.open_history)
                m.addAction(clip)
        except Exception:
            pass
        m.addSeparator()
        settings = QAction("Settings… ⚙️", m)
        settings.triggered.connect(lambda: self._primary._open_settings())
        m.addAction(settings)
        quit_ = QAction("Quit PixelPet", m)
        quit_.triggered.connect(QApplication.quit)
        m.addAction(quit_)

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.find_pets()


def install_tray(primary, icon: QIcon) -> Optional[PetTray]:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    if icon is None or icon.isNull():
        try:
            icon = QIcon(primary._anim.current_frame(64))     # the pet itself
        except Exception:
            icon = QIcon()
    tray = PetTray(primary, icon, parent=QApplication.instance())
    tray.show()
    return tray
