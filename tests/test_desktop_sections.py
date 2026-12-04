"""Desktop Sections: sorting files into sections, your own moves, layout, and the boxes.

Run:  python -m unittest tests.test_desktop_sections -v

Nothing here touches the real desktop: the manager points at a temp folder and
Windows' own icons are never hidden.
"""

import importlib
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF, QRect  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])


class LogicTests(unittest.TestCase):
    def setUp(self):
        import desktop_sections
        self.ds = desktop_sections
        self.tmp = tempfile.TemporaryDirectory()
        for name in ("Chrome.lnk", "Resume.pdf", "notes.txt", "cat.jpg", "song.mp3", "clip.mp4",
                     "backup.zip", "script.py", "mystery.xyz", "desktop.ini"):
            open(os.path.join(self.tmp.name, name), "wb").close()
        os.mkdir(os.path.join(self.tmp.name, "Projects"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_and_classify(self):
        items = {i.name: i for i in self.ds.scan([self.tmp.name], hide_ext=True)}
        self.assertNotIn("desktop.ini", items)
        self.assertEqual(items["Chrome.lnk"].kind, "app")
        self.assertEqual(items["Chrome.lnk"].label, "Chrome")       # shortcuts never show .lnk
        self.assertEqual(items["Resume.pdf"].label, "Resume")       # Explorer hides known extensions
        self.assertEqual(items["Projects"].kind, "folder")
        self.assertEqual(items["script.py"].kind, "code")
        self.assertEqual(items["mystery.xyz"].kind, "other")
        shown = {i.name: i for i in self.ds.scan([self.tmp.name], hide_ext=False)}
        self.assertEqual(shown["Resume.pdf"].label, "Resume.pdf")

    def test_assign_with_overrides(self):
        items = self.ds.scan([self.tmp.name], hide_ext=True)
        groups = [dict(g) for g in self.ds.DEFAULT_GROUPS] + [{"id": "work", "title": "Work", "kinds": []}]
        by = self.ds.assign(items, groups, {})
        names = lambda gid: sorted(i.name for i in by[gid])
        self.assertEqual(names("apps"), ["Chrome.lnk"])
        self.assertEqual(names("documents"), ["Resume.pdf", "notes.txt", "script.py"])
        self.assertEqual(names("images"), ["cat.jpg"])
        self.assertEqual(names("other"), ["mystery.xyz"])
        self.assertEqual(names("work"), [])
        resume = next(i for i in items if i.name == "Resume.pdf")
        by = self.ds.assign(items, groups, {resume.key: "work"})
        self.assertEqual(names("work"), ["Resume.pdf"])
        self.assertNotIn("Resume.pdf", names("documents"))
        by = self.ds.assign(items, groups, {resume.key: "deleted-section"})
        self.assertIn("Resume.pdf", names("documents"))             # unknown section: back by type

    def test_sorting(self):
        items = self.ds.scan([self.tmp.name], hide_ext=True)
        by_name = self.ds.sort_items(items, "name", [])
        self.assertEqual(by_name[0].name, "Projects")              # folders first
        order = [by_name[-1].key, by_name[-2].key]
        manual = self.ds.sort_items(items, "manual", order)
        self.assertEqual([i.key for i in manual[:2]], order)

    def test_layout_wraps_into_columns(self):
        sizes = [(f"g{n}", 356, 300) for n in range(5)]
        rects = self.ds.auto_layout(sizes, QRect(0, 0, 1920, 1000))
        self.assertEqual(rects["g0"].topLeft().x(), rects["g2"].topLeft().x())   # 3 fit in a column
        self.assertGreater(rects["g3"].x(), rects["g0"].x())                      # then a new column
        for a in rects.values():
            for b in rects.values():
                if a is not b:
                    self.assertFalse(a.intersects(b))

    def test_two_line_labels(self):
        from PySide6.QtGui import QFont, QFontMetrics
        fm = QFontMetrics(QFont("Segoe UI", 8))
        self.assertEqual(self.ds._two_lines(fm, "a.txt", 70), ["a.txt"])
        lines = self.ds._two_lines(fm, "A really quite long desktop file name that goes on.pdf", 70)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].endswith("…"))


class SearchLogicTests(unittest.TestCase):
    def item(self, name):
        import desktop_sections as ds
        return ds.DeskItem(name, name, ds.display_label(name, False, True), "document", False, 0.0, 0)

    def test_match_score_order(self):
        import desktop_sections as ds
        score = lambda name, q: ds.match_score(self.item(name), q.lower().split())
        self.assertEqual(score("Resume.pdf", "zip"), 0)
        self.assertGreater(score("Report.pdf", "rep"), score("Beach report.pdf", "rep"))       # start of name
        self.assertGreater(score("Beach report.pdf", "rep"), score("Prepare.pdf", "rep"))      # start of a word
        self.assertGreater(score("Resume.pdf", "pdf"), 0)                                      # hidden extension
        self.assertGreater(score("Tax return 2026.pdf", "2026 tax"), 0)                        # any word order
        self.assertEqual(score("Tax return 2026.pdf", "tax 2025"), 0)                          # every word needed

    def test_match_ranges_merge(self):
        import desktop_sections as ds
        self.assertEqual(ds.match_ranges("Beach report", ["rep", "repo"]), [(6, 10)])
        self.assertEqual(ds.match_ranges("Beach report", ["bea", "port"]), [(0, 3), (8, 12)])

    def test_describe(self):
        import desktop_search
        import desktop_sections as ds
        it = ds.DeskItem("C:/x/a.pdf", "a.pdf", "a", "document", False, time.time() - 3 * 86400, 2 * 1024 * 1024)
        self.assertEqual(desktop_search.describe(it), "PDF document  ·  2 MB  ·  3 days ago")
        self.assertEqual(desktop_search.human_size(512), "512 bytes")
        self.assertEqual(desktop_search.ago(time.time() - 30), "just now")


class GlassTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_glass_survives_other_modules_argtypes(self):
        """taskbar_service.py sets its own argtypes on the shared user32 function; that broke every
        section after the first one."""
        import ctypes
        import desktop_sections

        class Other(ctypes.Structure):
            _fields_ = [("x", ctypes.c_int)]
        shared = ctypes.windll.user32.SetWindowCompositionAttribute
        old = shared.argtypes
        shared.argtypes = [ctypes.c_void_p, ctypes.POINTER(Other)]
        try:
            desktop_sections._swca = None
            acc = desktop_sections._ACCENT_POLICY(4, 2, 0, 0)
            data = desktop_sections._WCA_DATA(19, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p),
                                              ctypes.sizeof(acc))
            self.assertFalse(desktop_sections._set_composition(0, data))     # no window: just False
            self.assertIsInstance(desktop_sections._enable_glass(0), bool)   # never raises
        finally:
            shared.argtypes = old


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = os.path.join(self.tmp.name, "Desktop")
        os.mkdir(self.desk)
        for name in ("a.pdf", "b.pdf", "c.png", "Game.lnk"):
            open(os.path.join(self.desk, name), "wb").close()
        import desktop_sections
        ds = importlib.reload(desktop_sections)
        ds.CONFIG_PATH = type(ds.CONFIG_PATH)(os.path.join(self.tmp.name, "desktop_sections.json"))
        ds.desktop_folders = lambda: [self.desk]
        ds.system_items = lambda: []
        ds._desktop_listview = lambda: 0              # never hide the real icons
        self.ds = ds
        self.mgr = ds.DesktopSections()
        self.mgr._tick_timer.stop()

    def tearDown(self):
        self.mgr._stop()
        self.mgr.deleteLater()
        self.tmp.cleanup()

    def test_on_builds_sections_and_remembers_moves(self):
        m = self.mgr
        m.set_enabled(True)
        m._tick_timer.stop()
        self.assertEqual(sorted(m.sections), ["apps", "documents", "images"])
        docs = m.sections["documents"]
        self.assertEqual([i.name for i in docs.items], ["a.pdf", "b.pdf"])
        for s in m.sections.values():                 # placed without overlapping
            for t in m.sections.values():
                if s is not t:
                    self.assertFalse(s.geometry().intersects(t.geometry()))
        m.move_to_section([os.path.join(self.desk, "b.pdf")], "apps", index=0)
        self.assertEqual(m.sections["apps"].items[0].name, "b.pdf")
        self.assertEqual(m.group("apps")["sort"], "manual")
        again = self.ds.DesktopSections()             # settings survive a restart
        self.assertEqual(again.cfg["overrides"][os.path.normcase(os.path.join(self.desk, "b.pdf"))], "apps")
        again.deleteLater()

    def test_custom_section_rename_delete(self):
        m = self.mgr
        m.set_enabled(True)
        gid = m.new_section()
        m.sections[gid]._close_editor(commit=False)
        self.assertIn(gid, m.sections)                # empty custom sections still show
        m.rename_section(gid, "Work")
        m.move_to_section([os.path.join(self.desk, "a.pdf")], gid)
        self.assertEqual([i.name for i in m.sections[gid].items], ["a.pdf"])
        m.delete_section(gid)
        self.assertNotIn(gid, m.sections)
        self.assertIn("a.pdf", [i.name for i in m.sections["documents"].items])   # back by type

    def test_rename_file_keeps_section(self):
        m = self.mgr
        m.set_enabled(True)
        m.move_to_section([os.path.join(self.desk, "c.png")], "documents")
        m.rename_item(os.path.join(self.desk, "c.png"), "photo")   # extension kept
        m.refresh()
        self.assertTrue(os.path.exists(os.path.join(self.desk, "photo.png")))
        self.assertIn("photo.png", [i.name for i in m.sections["documents"].items])

    def test_roll_up_and_hit_testing(self):
        m = self.mgr
        m.set_enabled(True)
        sec = m.sections["documents"]
        first = sec.cell_rect(0).center()
        self.assertEqual(sec.index_at(first), 0)
        m.set_rolled("documents", True)
        sec.settle()                                  # skip the roll-up animation
        self.assertEqual(sec.height(), self.ds.TITLE_H)
        self.assertEqual(sec.index_at(QPointF(first)), -1)
        m.set_rolled("documents", False)
        sec.settle()
        self.assertGreater(sec.height(), self.ds.TITLE_H)

    @unittest.skipUnless(sys.platform == "win32", "uses Windows' own file operations")
    def test_drop_from_another_folder(self):
        import time
        m = self.mgr
        m.set_enabled(True)
        src = os.path.join(self.tmp.name, "Downloads")
        os.mkdir(src)
        open(os.path.join(src, "report.pdf"), "w").close()
        gid = m.new_section()
        m.sections[gid]._close_editor(commit=False)
        m.bring_onto_desktop([src.replace("\\", "/") + "/report.pdf"], gid, copy=False)   # Qt-style path
        deadline = time.time() + 10
        while time.time() < deadline and not os.path.exists(os.path.join(self.desk, "report.pdf")):
            time.sleep(0.05)
        m.refresh()
        self.assertFalse(os.path.exists(os.path.join(src, "report.pdf")))
        self.assertEqual([i.name for i in m.sections[gid].items], ["report.pdf"])

    def test_search_lights_up_matches(self):
        m = self.mgr
        m.set_enabled(True)
        m.set_rolled("documents", True)
        m.sections["documents"].settle()
        m.open_search("b")
        s = m._search
        self.assertEqual([r[0].name for r in s.results], ["b.pdf"])
        docs = m.sections["documents"]
        self.assertEqual(docs._hits, {docs.items[1].key})
        self.assertFalse(docs.rolled)                             # rolled-up box opens for its match
        self.assertEqual(m.sections["images"]._hits, set())
        s.edit.setText("pdf")
        self.assertEqual(len(s.results), 2)
        self.assertEqual(s.chip_groups(), [])                     # all in one section: no chips
        s._move(1)
        self.assertEqual(docs.selected, {docs.items[1].key})      # arrow keys show it in its box
        s.edit.setText("")
        self.assertEqual(s.mode, "recent")
        self.assertEqual(m.query, "")
        s.hide()
        self.assertTrue(docs.rolled)                              # rolls back up afterwards

    def test_search_chips_filter(self):
        m = self.mgr
        m.set_enabled(True)
        open(os.path.join(self.desk, "game notes.txt"), "w").close()
        m.refresh()
        m.open_search("game")
        s = m._search
        self.assertEqual({g for g, _n in s.chip_groups()}, {"apps", "documents"})
        s.set_filter("documents")
        self.assertEqual([r[0].name for r in s.results], ["game notes.txt"])
        s.edit.setText("zzz")
        self.assertEqual(s.mode, "empty")
        s.hide()

    def test_theme_is_remembered(self):
        m = self.mgr
        self.assertEqual(m.theme, "glass")
        m.set_theme("amoled")
        m.set_theme("nonsense")                       # ignored
        self.assertEqual(self.ds.DesktopSections().theme, "amoled")
        top, bottom, _g = self.ds.theme_body("amoled", True)
        self.assertEqual((top.alpha(), bottom.rgb() & 0xFFFFFF), (255, 0))   # pure black for OLED

    def test_one_color_for_all(self):
        m = self.mgr
        m.set_enabled(True)
        m.set_all_color((34, 197, 94))
        self.assertTrue(all(s.accent == QColor(34, 197, 94) for s in m.sections.values()))
        self.assertEqual(self.ds.DesktopSections().cfg["all_color"], [34, 197, 94])
        m.set_all_color(None)
        self.assertNotEqual(m.sections["apps"].accent, m.sections["documents"].accent)

    def test_off_removes_sections(self):
        m = self.mgr
        m.set_enabled(True)
        m.set_enabled(False)
        self.assertEqual(m.sections, {})


if __name__ == "__main__":
    unittest.main()
