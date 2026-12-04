"""Headless tests for the live wallpaper settings, JARVIS requests and menu.

Run:  python -m unittest tests.test_live_wallpaper -v

Nothing here attaches a window to the real desktop: the manager's apply() is
replaced by a counter.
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

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication([])


class _TempAppData(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._tmp.name
        import live_wallpaper_store
        self.store = importlib.reload(live_wallpaper_store)   # paths follow APPDATA

    def tearDown(self):
        if self._old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old
        self._tmp.cleanup()

    def video(self, name: str) -> str:
        path = os.path.join(self._tmp.name, name)
        with open(path, "wb") as f:
            f.write(b"\0")
        return path


class StoreTests(_TempAppData):
    def test_defaults_and_bad_values(self):
        self.assertFalse(self.store.load()["enabled"])
        self.store.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.store.CONFIG_PATH.write_text(json.dumps(
            {"scene": "nope", "fit": "zoom", "speed": 99, "fps": 7, "kind": "x", "junk": 1}))
        cfg = self.store.load()
        self.assertEqual(cfg["scene"], "aurora")
        self.assertEqual(cfg["fit"], "fill")
        self.assertEqual(cfg["speed"], 4.0)
        self.assertEqual(cfg["fps"], 24)
        self.assertEqual(cfg["kind"], "scene")
        self.assertNotIn("junk", cfg)

    def test_request_scene_and_controls(self):
        ok, _ = self.store.request("synthwave please")
        self.assertTrue(ok)
        cfg = self.store.load()
        self.assertEqual((cfg["enabled"], cfg["kind"], cfg["scene"]), (True, "scene", "synthwave"))
        self.store.request("pause")
        self.assertTrue(self.store.load()["paused"])
        self.store.request("resume")
        self.assertFalse(self.store.load()["paused"])
        seq = self.store.load()["next_seq"]
        self.store.request("next")
        self.assertEqual(self.store.load()["next_seq"], seq + 1)
        self.store.request("off")
        self.assertFalse(self.store.load()["enabled"])

    def test_request_files_and_folders(self):
        clip = self.video("b.mp4")
        self.video("a.gif")
        ok, _ = self.store.request(clip)
        self.assertTrue(ok)
        self.assertEqual(self.store.load()["path"], clip)
        ok, msg = self.store.request(self._tmp.name)          # folder → first video, sorted
        self.assertTrue(ok, msg)
        self.assertTrue(self.store.load()["path"].endswith("a.gif"))
        ok, _ = self.store.request(os.path.join(self._tmp.name, "notes.txt"))
        self.assertFalse(ok)
        ok, _ = self.store.request("a dancing hamster")
        self.assertFalse(ok)


class ManagerTests(_TempAppData):
    def setUp(self):
        super().setUp()
        import live_wallpaper
        self.lw = importlib.reload(live_wallpaper)
        self.applied = 0

        def fake_apply():
            self.applied += 1
        self.mgr = self.lw.LiveWallpaperManager()
        self.mgr.apply = fake_apply
        self.mgr._tick_timer.stop()

    def tearDown(self):
        self.mgr._rebuild_timer.stop()
        self.mgr.deleteLater()
        super().tearDown()

    def test_every_scene_has_a_shader(self):
        self.assertEqual(set(self.lw._SCENES), set(self.store.SCENES))

    def test_menu_builds(self):
        menu = QMenu()
        self.mgr.populate_menu(menu)
        titles = [a.text() for a in menu.actions()]
        self.assertIn("Live Wallpaper On", titles)
        self.assertTrue(any("Animated Scenes" in t for t in titles))
        self.mgr.cfg["enabled"] = True
        menu2 = QMenu()
        self.mgr.populate_menu(menu2)
        self.assertIn("Next Wallpaper ⏭", [a.text() for a in menu2.actions()])

    def test_picks_up_jarvis_changes(self):
        self.store.request("ocean")
        self.mgr._mtime = -1                  # make sure the file looks changed
        self.mgr._tick()
        self.assertEqual(self.mgr.cfg["scene"], "ocean")
        self.assertEqual(self.applied, 1)

    def test_playlist_next_and_shuffle(self):
        a, b, c = self.video("a.mp4"), self.video("b.mp4"), self.video("c.mp4")
        self.mgr.cfg.update(kind="video", path=a, enabled=True)
        played = []
        self.mgr.set_video = played.append
        self.mgr.next_wallpaper()
        self.mgr.next_wallpaper(-1)
        self.assertEqual(played, [b, c])
        self.mgr.cfg["shuffle"] = True
        for _ in range(10):
            self.mgr.next_wallpaper()
        self.assertTrue(all(p != a for p in played[2:]))

    def test_big_videos_get_a_smooth_copy(self):
        need = self.lw._needs_copy
        hd = (1920, 1080)
        self.assertTrue(need({"w": 3840, "h": 2160, "fps": 30, "bitrate": 8_000_000}, hd, 30))
        self.assertTrue(need({"w": 1920, "h": 1080, "fps": 60, "bitrate": 8_000_000}, hd, 30))
        self.assertTrue(need({"w": 1920, "h": 1080, "fps": 30, "bitrate": 40_000_000}, hd, 30))
        self.assertFalse(need({"w": 1920, "h": 1080, "fps": 30, "bitrate": 8_000_000}, hd, 30))
        self.assertFalse(need({"w": 1920, "h": 1080, "fps": 60, "bitrate": 8_000_000}, hd, 60))

    def test_ready_copy_is_played_instead_of_original(self):
        clip = self.video("big.mp4")
        target, fps = self.mgr._copy_settings()
        copy = self.lw._cache_path(clip, target, fps)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(b"x")
        self.assertEqual(self.mgr._source_for(clip), str(copy))
        self.mgr.cfg["optimize"] = False
        self.assertEqual(self.mgr._source_for(clip), clip)

    def test_scene_next_cycles(self):
        keys = list(self.store.SCENES)
        self.mgr.cfg.update(kind="scene", scene=keys[-1])
        self.mgr.next_wallpaper()
        self.assertEqual(self.mgr.cfg["scene"], keys[0])


if __name__ == "__main__":
    unittest.main()
