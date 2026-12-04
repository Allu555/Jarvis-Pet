"""Pomodoro, File Explorer copy progress, game mode, clipboard drop-down, notification filter.

Run:  python -m unittest tests.test_island_extras -v
"""

import os
import sys
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])


class PomodoroTests(unittest.TestCase):
    def setUp(self):
        from focus_session import FocusSession
        self.t = [0.0]
        self.f = FocusSession(clock=lambda: self.t[0])

    def run_out(self):
        self.t[0] += self.f.remaining() + 0.1
        self.assertTrue(self.f.poll())

    def test_full_set(self):
        f = self.f
        f.start_pomodoro(work=25, short=5, long=15, rounds=2)
        self.assertTrue(f.quiet)
        self.run_out()
        self.assertEqual(f.advance(), "break")
        self.assertTrue(f.in_break)
        self.assertFalse(f.quiet)                      # notifications back on during a break
        self.assertEqual(round(f.remaining() / 60), 5)
        self.run_out()
        self.assertEqual(f.advance(), "focus")
        self.assertEqual(f.round, 2)
        self.run_out()
        self.assertEqual(f.advance(), "break")
        self.assertEqual(round(f.remaining() / 60), 15)   # long break after the last round
        self.run_out()
        self.assertEqual(f.advance(), "")
        self.assertFalse(f.active)
        self.assertEqual(f.sessions_today, 2)          # breaks don't count as sessions
        self.assertEqual(f.minutes_today, 50)

    def test_skip_and_stop(self):
        f = self.f
        f.start_pomodoro()
        self.assertEqual(f.skip(), "break")
        self.assertEqual(f.skip(), "focus")
        self.assertEqual(f.round, 2)
        f.stop()
        self.assertFalse(f.active)
        self.assertFalse(f.pomodoro)

    def test_plain_session_is_unchanged(self):
        f = self.f
        f.start(25)
        self.run_out()
        self.assertEqual(f.advance(), "")
        self.assertFalse(f.active)
        self.assertEqual(f.skip(), "")


class CopyTrackerTests(unittest.TestCase):
    def make(self):
        from copy_watcher import CopyTracker
        self.windows = []
        self.t = [0.0]
        return CopyTracker(lister=lambda: list(self.windows), clock=lambda: self.t[0])

    def test_percent_parsing(self):
        from copy_watcher import parse_percent
        self.assertEqual(parse_percent("41% complete"), 41)
        self.assertEqual(parse_percent("41 % terminé"), 41)
        self.assertIsNone(parse_percent("Progress"))

    def test_started_progress_completed(self):
        tr = self.make()
        self.windows = [(7, "Progress")]
        self.assertEqual(tr.poll(), [])                # not started until there is a %
        self.windows = [(7, "10% complete")]
        self.assertEqual([e.kind for e in tr.poll()], ["started"])
        for i in range(1, 9):
            self.t[0] = i
            self.windows = [(7, f"{10 + i * 10}% complete")]
            tr.poll()
        self.assertEqual(tr.active[7].percent, 90)
        self.assertAlmostEqual(tr.active[7].seconds_left(), 1.0)
        self.windows = []
        self.t[0] = 9
        self.assertEqual([e.kind for e in tr.poll()], ["completed"])

    def test_closed_early_is_cancelled(self):
        tr = self.make()
        self.windows = [(7, "12% complete")]
        tr.poll()
        self.t[0] = 5
        self.windows = [(7, "14% complete")]
        tr.poll()
        self.windows = []
        self.t[0] = 6
        self.assertEqual([e.kind for e in tr.poll()], ["cancelled"])


class GameModeTests(unittest.TestCase):
    def test_detection_rule(self):
        from game_mode import looks_like_game
        self.assertTrue(looks_like_game(True, False, True, "eldenring.exe"))
        self.assertTrue(looks_like_game(False, True, False, "valorant-win64-shipping.exe"))
        self.assertFalse(looks_like_game(False, True, True, "notepad.exe"))       # has a title bar
        self.assertFalse(looks_like_game(False, True, False, "chrome.exe"))       # full-screen YouTube
        self.assertFalse(looks_like_game(True, True, False, "vlc.exe"))
        self.assertFalse(looks_like_game(False, False, False, "game.exe"))        # windowed

    def test_hides_and_restores(self):
        import game_mode
        store = {}
        settings = types.SimpleNamespace(get=lambda k, d=None: store.get(k, d),
                                         set=lambda k, v, save_now=False: store.__setitem__(k, v))
        gm = game_mode.GameMode(settings)
        gm._timer.stop()
        island, hidden_already = QWidget(), QWidget()
        island.show()
        gm.register_island(island)
        gm.register_island(hidden_already)
        gm.set_forced(True)
        self.assertTrue(gm.active)
        self.assertFalse(island.isVisible())
        self.assertTrue(island._game_hidden)
        gm.set_forced(False)
        if not gm.active:                                  # no real game in front
            self.assertTrue(island.isVisible())
            self.assertFalse(hidden_already.isVisible())   # stays as it was
        gm.set_mode("off")
        self.assertEqual(store["game_mode"], "off")
        island.close()


class ClipboardTests(unittest.TestCase):
    def test_store(self):
        from clipboard_dropdown import MAX_ITEMS, ClipStore
        s = ClipStore()
        s.add("hello")
        s.add("world")
        s.add("hello")
        self.assertEqual([i["text"] for i in s.items], ["hello", "world"])
        self.assertFalse(s.add("Xk9$mPq2!vLr8#Tz"))        # looks like a password
        self.assertFalse(s.add("   "))
        for i in range(MAX_ITEMS + 5):
            s.add(f"item {i}")
        self.assertEqual(len(s.items), MAX_ITEMS)
        self.assertEqual(s.search("item 3")[0]["text"], f"item {MAX_ITEMS + 4}")   # newest match first
        s.remove("item 34")
        self.assertNotIn("item 34", [i["text"] for i in s.items])

    def test_panel_copies_the_choice(self):
        from clipboard_dropdown import ClipboardDropdown, ClipStore
        s = ClipStore()
        s.add("first")
        s.add("second")
        panel = ClipboardDropdown(s)
        panel.open()
        self.assertEqual(panel.list.count(), 2)
        panel.search.setText("fir")
        self.assertEqual(panel.list.count(), 1)
        panel._prev_hwnd = 0                                # nothing to paste into: copy only
        panel._choose(panel.list.item(0), paste=True)
        self.assertEqual(QGuiApplication.clipboard().text(), "first")
        self.assertFalse(panel.isVisible())
        panel.deleteLater()


class NotificationFilterTests(unittest.TestCase):
    def test_modes(self):
        from origin_island import OriginIsland
        mode = ["all"]
        fake = types.SimpleNamespace(notification_mode=lambda: mode[0], CHAT_APPS=OriginIsland.CHAT_APPS)
        check = lambda app: OriginIsland.mirrors_notification(fake, app)
        self.assertTrue(check("Visual Studio Code"))
        mode[0] = "chats"
        self.assertTrue(check("WhatsApp"))
        self.assertTrue(check("Discord"))
        self.assertFalse(check("NVIDIA App"))
        mode[0] = "off"
        self.assertFalse(check("WhatsApp"))


if __name__ == "__main__":
    unittest.main()
