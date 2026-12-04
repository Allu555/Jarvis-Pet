"""Desktop widgets stay hidden until the user switches them on.

Run:  python -m unittest tests.test_desktop_widgets_switch -v
"""

import importlib
import json
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])


class WidgetSwitchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        import desktop_widgets
        self.dw = importlib.reload(desktop_widgets)
        self.dw.CONFIG_FILE = type(self.dw.CONFIG_FILE)(os.path.join(self._tmp.name, "desktop_widgets.json"))

        class NoLockScreen(self.dw.QObject):      # never touch the real Windows lock screen
            enabled = False
        self.dw.LockScreenArt = NoLockScreen

    def tearDown(self):
        self._tmp.cleanup()

    def make(self, saved=None):
        if saved is not None:
            with open(self.dw.CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(saved, f)
        mgr = self.dw.DesktopWidgetManager()
        self.addCleanup(mgr.deleteLater)
        return mgr

    def test_nothing_shows_at_start_by_default(self):
        self.assertEqual(self.make().all_widgets(), [])

    def test_old_settings_with_widgets_enabled_still_start_hidden(self):
        mgr = self.make({"clock": {"enabled": True}, "music": {"enabled": True},
                         "weather": {"enabled": True}})
        self.assertEqual(mgr.all_widgets(), [])

    def test_switching_on_shows_the_picked_widgets_and_is_remembered(self):
        mgr = self.make()
        mgr.set_show(True, save=False)
        self.assertIsNotNone(mgr.clock)
        self.assertIn("weather", mgr.extras)
        self.assertNotIn("todos", mgr.extras)          # not picked by default
        mgr.set_show(False, save=False)
        self.assertEqual(mgr.all_widgets(), [])
        self.assertTrue(mgr.cfg["clock"]["enabled"])   # the picks are kept

    def test_picking_a_widget_turns_widgets_on(self):
        mgr = self.make()
        mgr.set_extra("todos", True, save=False)
        self.assertTrue(mgr.cfg["show"])
        self.assertIn("todos", mgr.extras)


if __name__ == "__main__":
    unittest.main()
