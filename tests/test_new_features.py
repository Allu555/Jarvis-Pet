"""Headless tests for throw physics, smart reactions and the JARVIS pet bridge.

Run:  python -m unittest tests.test_new_features -v
"""

import os
import sys
import tempfile
import time
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "jarvis"))

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

import movement  # noqa: E402
from movement import MovementController, PetState  # noqa: E402
import reactions  # noqa: E402
from reactions import ReactionMonitor  # noqa: E402

SIZE = 80
DT = 1 / 60


def simulate(mc: MovementController, seconds: float):
    for _ in range(int(seconds / DT)):
        mc.update(DT, pet_size=SIZE)
        if mc.state != PetState.FALL:
            break


def throw(mc: MovementController, start, dx_per_frame, dy_per_frame, frames=5):
    """Fake a fast drag ending in a release, 10 ms per frame on a fake clock
    (real sleeps made the flick speed depend on machine load)."""
    from unittest import mock
    t = [time.monotonic()]
    with mock.patch.object(movement.time, "monotonic", lambda: t[0]):
        x, y = start
        mc.start_drag(x, y)
        for _ in range(frames):
            t[0] += 0.01
            x += dx_per_frame
            y += dy_per_frame
            mc.drag_to(x, y, SIZE)
        mc.end_drag(SIZE)


class ThrowPhysicsTests(unittest.TestCase):
    def setUp(self):
        self.mc = MovementController(follow_cursor=False)
        self.left, self.right, self.floor = self.mc._bounds_at(500, 300, SIZE)

    def test_fast_flick_becomes_throw_and_lands_on_floor(self):
        throw(self.mc, (400, 300), 25, -10)
        self.assertEqual(self.mc.state, PetState.FALL)
        self.assertGreater(self.mc._vx, movement.THROW_MIN_SPEED / 2)
        simulate(self.mc, 15)
        self.assertEqual(self.mc.state, PetState.LAND)
        self.assertAlmostEqual(self.mc.y, self.floor, delta=1)
        ev = self.mc.pop_landing_event()
        self.assertTrue(ev["thrown"])
        self.assertIsNone(self.mc.pop_landing_event(), "landing event must be one-shot")

    def test_slow_release_near_floor_just_lands(self):
        self.mc.start_drag(300, self.floor - 5)
        time.sleep(0.12)  # hand stopped before release
        self.mc.end_drag(SIZE)
        self.assertEqual(self.mc.state, PetState.LAND)
        self.assertFalse(self.mc._was_thrown)

    def test_gentle_drop_from_height_falls_without_throw(self):
        self.mc.start_drag(300, 100)
        time.sleep(0.12)
        self.mc.end_drag(SIZE)
        self.assertEqual(self.mc.state, PetState.FALL)
        simulate(self.mc, 15)
        ev = self.mc.pop_landing_event()
        self.assertFalse(ev["thrown"])

    def test_wall_bounce_reverses_and_stays_in_bounds(self):
        throw(self.mc, (self.right - 200, 200), 60, 0)
        positions = []
        for _ in range(int(10 / DT)):
            self.mc.update(DT, pet_size=SIZE)
            positions.append(self.mc.x)
            if self.mc.state != PetState.FALL:
                break
        self.assertTrue(all(self.left <= x <= self.right for x in positions))
        self.assertLess(positions[-1], max(positions), "should bounce back off the right wall")

    def test_hard_slam_is_dizzy(self):
        throw(self.mc, (500, 0), 0, 80)
        simulate(self.mc, 15)
        ev = self.mc.pop_landing_event()
        self.assertTrue(ev["dizzy"])
        self.assertGreaterEqual(ev["bounces"], 1)

    def test_hold_action_keeps_state(self):
        self.mc.hold_action("happy", 5.0)
        for _ in range(60):
            self.mc.update(DT, pet_size=SIZE)
        self.assertEqual(self.mc.state, PetState.HAPPY)

    def test_huge_delta_is_clamped(self):
        self.mc.start_drag(300, 100)
        time.sleep(0.12)
        self.mc.end_drag(SIZE)
        self.mc.update(30.0, pet_size=SIZE)   # e.g. resumed from sleep
        self.assertGreaterEqual(self.mc.y, 100)
        self.assertLessEqual(self.mc.y, self.floor)


class ReactionTests(unittest.TestCase):
    def setUp(self):
        self._orig = (reactions.read_battery, reactions.read_cpu_times,
                      reactions.seconds_since_last_input)
        reactions.seconds_since_last_input = lambda: 1.0

    def tearDown(self):
        (reactions.read_battery, reactions.read_cpu_times,
         reactions.seconds_since_last_input) = self._orig

    def _monitor(self, battery):
        reactions.read_battery = lambda: battery[0]
        reactions.read_cpu_times = lambda: None
        m = ReactionMonitor()
        m._next_poll = 0.0          # tests drive their own fake clock
        m._check_late_night = lambda now: None
        return m

    def test_battery_low_then_charging(self):
        battery = [(18, False)]
        m = self._monitor(battery)
        t = 1000.0
        r = m.poll(t)
        self.assertIsNotNone(r)
        self.assertIn("18%", r.message)
        battery[0] = (15, False)
        self.assertIsNone(m.poll(t + 100), "must not repeat the 20% warning")
        battery[0] = (16, True)
        r = m.poll(t + 200)
        self.assertIn("charging", r.message.lower())

    def test_rate_limited(self):
        battery = [(9, False)]
        m = self._monitor(battery)
        self.assertIsNotNone(m.poll(1000.0))
        self.assertIsNone(m.poll(1001.0), "poll interval not reached")

    def test_cpu_hot_after_consecutive_polls(self):
        m = self._monitor([None])
        ticks = iter([(0, 0)] + [(i * 5, i * 100) for i in range(1, 10)])  # 95% busy
        reactions.read_cpu_times = lambda: next(ticks)
        m._prev_cpu = (0, 0)
        out = [m.poll(1000.0 + i * 11) for i in range(4)]
        self.assertTrue(any(r and "CPU" in r.message for r in out))

    def test_break_reminder(self):
        m = self._monitor([None])
        m._active_since = 0.0
        r = m.poll(reactions.BREAK_AFTER + 20)
        self.assertIsNotNone(r)
        self.assertEqual(r.anim, "idea")


class BridgeTests(unittest.TestCase):
    def test_jarvis_bridge_roundtrip(self):
        import pet_bridge
        from pet_link import JarvisLink

        port = 47000 + os.getpid() % 1000
        pet_bridge.PET_BRIDGE_PORT = port
        import pet_link
        pet_link.PET_BRIDGE_PORT = port
        link = JarvisLink()
        self.assertTrue(link.ok)
        got = []
        link.event_received.connect(lambda e, t: got.append((e, t)))

        pet_bridge.notify_status("Thinking…")
        pet_bridge.notify_status("Executing: open_application")
        pet_bridge.notify("speaking", "Hello, sir.")
        pet_bridge.notify_status("Idle")
        deadline = time.time() + 2
        while len(got) < 4 and time.time() < deadline:
            APP.processEvents()
            time.sleep(0.01)
        link.close()
        self.assertEqual(got, [
            ("thinking", ""),
            ("working", "open_application"),
            ("speaking", "Hello, sir."),
            ("idle", ""),
        ])

    def test_notify_without_listener_never_raises(self):
        import pet_bridge
        pet_bridge.PET_BRIDGE_PORT = 1  # nothing there
        pet_bridge.notify("idle")


class FakePet:
    def __init__(self, pet_type, x, y=900, size=80, free=True):
        self.pet_type, self.x, self.y, self.size, self.free = pet_type, x, y, size, free
        self.log = []

    def is_available_for_interaction(self):
        return self.free

    def interaction_position(self):
        return self.x, self.y, self.size

    def play_interaction_step(self, action, text, hold):
        self.log.append((action, text))


class DeletedPet(FakePet):
    def play_interaction_step(self, action, text, hold):
        raise RuntimeError("Internal C++ object already deleted.")


class InteractionTests(unittest.TestCase):
    def _director(self):
        import interactions
        self.clock = [1000.0]
        rng = __import__("random").Random(1)
        rng.random = lambda: 0.0          # always "meet" when allowed
        return interactions.InteractionDirector(
            schedule=lambda delay, fn: fn(), rng=rng, clock=lambda: self.clock[0])

    def test_close_pair_plays_scene(self):
        d = self._director()
        a, b = FakePet("goku", 100), FakePet("pikachu", 150)
        self.assertTrue(d.check([a, b]))
        self.assertTrue(a.log and b.log)

    def test_far_or_busy_pets_do_not_interact(self):
        d = self._director()
        self.assertFalse(d.check([FakePet("goku", 100), FakePet("naruto", 800)]))
        self.assertFalse(d.check([FakePet("goku", 100), FakePet("naruto", 120, free=False)]))
        self.assertFalse(d.check([FakePet("goku", 100, y=100), FakePet("naruto", 120, y=900)]))

    def test_cooldowns(self):
        import interactions
        d = self._director()
        a, b = FakePet("goku", 100), FakePet("naruto", 150)
        self.assertTrue(d.check([a, b]))
        self.clock[0] += 5
        self.assertFalse(d.check([a, b]), "global cooldown")
        self.clock[0] += interactions.GLOBAL_COOLDOWN
        self.assertFalse(d.check([a, b]), "pair cooldown")
        self.clock[0] += interactions.PAIR_COOLDOWN
        self.assertTrue(d.check([a, b]))

    def test_pair_scene_lines_go_to_right_character(self):
        d = self._director()
        nezuko, tanjiro = FakePet("nezuko", 100), FakePet("tanjiro", 150)
        d.check([nezuko, tanjiro])           # nezuko listed first → swapped cast
        self.assertIn("Nezuko!", tanjiro.log[0][1])
        self.assertIn("Mmh", nezuko.log[0][1])

    def test_deleted_pet_mid_scene_does_not_crash(self):
        d = self._director()
        self.assertTrue(d.check([DeletedPet("goku", 100), FakePet("luffy", 150)]))


class WindowPerchTests(unittest.TestCase):
    def setUp(self):
        from window_surfaces import Surface
        self.Surface = Surface
        self.mc = MovementController(follow_cursor=False)
        _, _, self.floor = self.mc._bounds_at(200, 300, SIZE)
        self.top = self.floor - 150          # window top edge, above floor
        self.windows = [Surface(1, 100, self.top, 100, 500)]
        self.mc.surface_provider = lambda: self.windows
        self.stand = MovementController._stand_y(self.windows[0], SIZE)

    def _drop_from_above(self, x=250):
        self.mc.start_drag(x, self.top - 300)
        time.sleep(0.12)
        self.mc.end_drag(SIZE)
        simulate(self.mc, 10)

    def _tick(self, n=1):
        for _ in range(n):
            self.mc.update(DT, pet_size=SIZE)

    def test_falls_onto_window_ledge(self):
        self._drop_from_above()
        self.assertTrue(self.mc.is_perched)
        self.assertAlmostEqual(self.mc.y, self.stand, delta=1)
        self.assertTrue(self.mc.pop_landing_event()["perched"])

    def test_misses_ledge_when_not_above_it(self):
        self._drop_from_above(x=700)
        self.assertFalse(self.mc.is_perched)
        self.assertAlmostEqual(self.mc.y, self.floor, delta=1)

    def test_rides_moving_window(self):
        self._drop_from_above()
        x0 = self.mc._x
        self.windows = [self.Surface(1, 160, self.top - 40, 160, 560)]
        self._tick()
        self.assertAlmostEqual(self.mc._x, x0 + 60, delta=1)
        self.assertAlmostEqual(self.mc._y, self.stand - 40, delta=1)
        self.assertTrue(self.mc.is_perched)

    def test_falls_when_window_closes(self):
        self._drop_from_above()
        self.windows = []
        self._tick(2)
        self.assertFalse(self.mc.is_perched)
        simulate(self.mc, 10)
        self.assertAlmostEqual(self.mc.y, self.floor, delta=1)

    def test_falls_when_spot_gets_covered(self):
        self._drop_from_above(x=250)
        # Another window now covers the middle of the ledge, under the pet
        self.windows = [self.Surface(1, 100, self.top, 100, 200),
                        self.Surface(1, 100, self.top, 420, 500)]
        self._tick()
        self.assertEqual(self.mc.state, PetState.FALL)

    def test_walks_off_ledge_end(self):
        self._drop_from_above()
        simulate_until_idle = 0
        while self.mc.state == PetState.LAND and simulate_until_idle < 60:
            self._tick(); simulate_until_idle += 1
        old = movement.WALK_OFF_CHANCE
        movement.WALK_OFF_CHANCE = 1.0
        try:
            self.mc._transition(PetState.WALK_RIGHT)
            self.mc._state_until = time.monotonic() + 60
            for _ in range(int(8 / DT)):
                self._tick()
                if self.mc.state == PetState.FALL:
                    break
            self.assertEqual(self.mc.state, PetState.FALL)
            self.assertFalse(self.mc.is_perched)
        finally:
            movement.WALK_OFF_CHANCE = old

    def test_hops_up_onto_window(self):
        self.mc.set_position(250, self.floor, SIZE)
        old = movement.HOP_CHANCE
        movement.HOP_CHANCE = 1.0
        try:
            self.assertTrue(self.mc._try_hop())
        finally:
            movement.HOP_CHANCE = old
        simulate(self.mc, 10)
        self.assertTrue(self.mc.is_perched)
        ev = self.mc.pop_landing_event()
        self.assertTrue(ev["hop"] and not ev["dizzy"])

    def test_follow_cursor_disables_perching(self):
        self._drop_from_above()
        self.mc.follow_cursor = True
        self.mc.update(DT, cursor_x=10, cursor_y=10, pet_size=SIZE)
        self.assertFalse(self.mc.is_perched)

    def test_visible_top_edges_occlusion(self):
        from window_surfaces import visible_top_edges
        windows = [
            (10, (300, 0, 500, 400), True),     # front window covers x 300-500 at y=100
            (20, (100, 100, 800, 600), True),   # back window, top edge y=100
        ]
        segs = [(s[3], s[4]) for s in visible_top_edges(windows) if s[0] == 20]
        self.assertEqual(segs, [(100, 300), (500, 800)])

    def test_real_window_scan_runs(self):
        from window_surfaces import WindowSurfaceProvider
        surfaces = WindowSurfaceProvider()()
        self.assertIsInstance(surfaces, list)


class DownloadTrackerTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from download_watcher import DownloadTracker
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.now = [100.0]
        self.tracker = DownloadTracker(self.dir, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, size):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(b"x" * size)

    def _poll(self, dt=1.0):
        self.now[0] += dt
        return [(e.kind, e.name) for e in self.tracker.poll()]

    def test_existing_files_are_not_announced(self):
        self._write("old.zip", 10)
        self.assertEqual(self._poll(), [])
        self.assertEqual(self._poll(), [])

    def test_chrome_flow_unconfirmed_rename_then_complete(self):
        self._poll()
        self._write("Unconfirmed 123.crdownload", 1000)
        self.assertEqual(self._poll(), [("started", "Preparing download…")])
        os.rename(os.path.join(self.dir, "Unconfirmed 123.crdownload"),
                  os.path.join(self.dir, "movie.mp4.crdownload"))
        self._write("movie.mp4.crdownload", 50_000)
        self.assertEqual(self._poll(), [], "rename must not look like a new download")
        dl = list(self.tracker.active.values())[0]
        self.assertEqual(dl.display_name, "movie.mp4")
        self.assertGreater(dl.speed, 0)
        os.rename(os.path.join(self.dir, "movie.mp4.crdownload"), os.path.join(self.dir, "movie.mp4"))
        self.assertEqual(self._poll(), [("completed", "movie.mp4")])
        self.assertEqual(self.tracker.active, {})
        self.assertEqual(self._poll(), [], "completion announced once")

    def test_firefox_flow(self):
        self._poll()
        self._write("doc.pdf", 0)
        self._write("doc.pdf.part", 500)
        self.assertEqual(self._poll(), [("started", "doc.pdf")])
        os.remove(os.path.join(self.dir, "doc.pdf.part"))
        self._write("doc.pdf", 900)
        self.assertEqual(self._poll(), [("completed", "doc.pdf")])

    def test_cancelled_download(self):
        self._poll()
        self._write("big.iso.crdownload", 10)
        self._poll()
        os.remove(os.path.join(self.dir, "big.iso.crdownload"))
        self.assertEqual(self._poll(), [("cancelled", "big.iso")])

    def test_tiny_download_between_polls(self):
        self._poll()
        self._write("photo.jpg", 2048)
        self.assertEqual(self._poll(), [("completed", "photo.jpg")])

    def test_format_bytes(self):
        from download_watcher import format_bytes
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1536), "1.5 KB")
        self.assertEqual(format_bytes(5 * 1024 ** 3), "5.0 GB")


class PetCareTests(unittest.TestCase):
    def _stats(self, **kw):
        from pet_care import CareStats
        return CareStats(last=1000.0, **kw)

    def test_decay_over_an_hour_awake(self):
        s = self._stats()
        for i in range(1, 61):                         # 60 one-minute ticks
            s.advance(1000.0 + i * 60, sleeping=False, user_active=True)
        self.assertAlmostEqual(s.fullness, 70, delta=0.5)
        self.assertAlmostEqual(s.happiness, 72, delta=0.5)
        self.assertAlmostEqual(s.energy, 74, delta=0.5)
        self.assertAlmostEqual(s.xp, 120, delta=1)

    def test_sleeping_restores_energy(self):
        s = self._stats(energy=10)
        for i in range(1, 61):
            s.advance(1000.0 + i * 60, sleeping=True, user_active=False)
        self.assertGreater(s.energy, 50)
        self.assertEqual(s.xp, 0)

    def test_multiple_windows_do_not_double_count(self):
        a = self._stats()
        for i in range(1, 61):
            t = 1000.0 + i * 60
            a.advance(t, False, True)
            a.advance(t, False, True)                  # second window, same instant
        self.assertAlmostEqual(a.fullness, 70, delta=0.5)

    def test_long_gap_is_gentle(self):
        from pet_care import OFFLINE_FLOOR
        s = self._stats(fullness=90, happiness=90, energy=10)
        self.assertEqual(s.advance(1000.0 + 3 * 24 * 3600, False, True), [])
        self.assertEqual(s.fullness, OFFLINE_FLOOR)
        self.assertEqual(s.happiness, OFFLINE_FLOOR)
        self.assertEqual(s.energy, 100.0)
        low = self._stats(fullness=20)
        low.advance(1000.0 + 24 * 3600, False, True)
        self.assertEqual(low.fullness, 20, "never pushed lower while away")

    def test_feed_play_and_refusals(self):
        s = self._stats(fullness=40, energy=50, happiness=40)
        msg, anim, _ = s.feed("onigiri", 0)
        self.assertEqual((anim, s.fullness), ("happy", 80))
        s.fullness = 99
        msg, anim, _ = s.feed("cake", 0)
        self.assertIn("stuffed", msg)
        s.energy = 5
        msg, anim, _ = s.play(0)
        self.assertIn("sleepy", msg)
        s.energy = 50
        msg, anim, _ = s.play(0)
        self.assertEqual(anim, "jump")
        self.assertEqual(s.happiness, 66)              # 40 + 6 (onigiri) + 20

    def test_level_up_event(self):
        from pet_care import xp_for_level
        s = self._stats(xp=xp_for_level(2) - 1)
        _, _, events = s.feed("apple", 0)
        self.assertEqual(events, ["level_up"])
        self.assertEqual(s.level, 2)

    def test_nag_once_per_cooldown(self):
        from pet_care import NAG_COOLDOWN
        s = self._stats(fullness=10)
        self.assertIn("nag:hungry", s.advance(1060.0, False, True))
        self.assertEqual(s.advance(1120.0, False, True), [])
        s.last = 1000.0 + NAG_COOLDOWN
        self.assertIn("nag:hungry", s.advance(1000.0 + NAG_COOLDOWN + 60, False, True))

    def test_store_roundtrip(self):
        import tempfile
        from pathlib import Path
        from pet_care import CareStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "care.json"
            st = CareStore(path)
            st.get("goku").xp = 500
            st.save()
            again = CareStore(path)
            self.assertEqual(again.get("goku").xp, 500)
            self.assertEqual(again.get("goku").level, 6)
            path.write_text("{corrupt", encoding="utf-8")
            self.assertEqual(CareStore(path).get("goku").xp, 0)   # survives bad file


class TodoStoreTests(unittest.TestCase):
    def test_add_toggle_remove_and_order(self):
        from todos import TodoStore
        with tempfile.TemporaryDirectory() as d:
            t = [1000.0]
            st = TodoStore(Path(d) / "todos.json", clock=lambda: t[0])
            a = st.add("  buy   milk ")
            self.assertEqual(a["text"], "buy milk")
            self.assertIs(st.add("Buy milk"), a)            # no duplicate open items
            b = st.add("call mum")
            self.assertIsNone(st.add("   "))
            t[0] += 5
            st.toggle(a["id"])
            self.assertEqual([i["text"] for i in st.items()], ["call mum", "buy milk"])
            self.assertEqual([i["text"] for i in st.open_items()], ["call mum"])
            self.assertEqual(st.find("mum")["id"], b["id"])
            self.assertEqual(st.clear_done(), 1)
            self.assertTrue(st.remove(b["id"]))
            self.assertEqual(st.items(), [])

    def test_sees_changes_from_another_process(self):
        from todos import TodoStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "todos.json"
            island, jarvis = TodoStore(path), TodoStore(path)
            island.items()
            jarvis.add("from jarvis")
            os.utime(path, (time.time() + 5, time.time() + 5))   # make mtime change visible
            self.assertEqual([i["text"] for i in island.items()], ["from jarvis"])
            path.write_text("not json", encoding="utf-8")
            os.utime(path, (time.time() + 10, time.time() + 10))
            self.assertEqual(island.items(), [])                # survives a bad file


class TodoIntentTests(unittest.TestCase):
    def test_jarvis_todo_phrases(self):
        from brain.intent import try_fast_intent as f
        self.assertEqual(f("Jarvis, add buy milk to my to-do list"), ("add_todo", {"text": "buy milk"}))
        self.assertEqual(f("put call mum on my todo list"), ("add_todo", {"text": "call mum"}))
        self.assertEqual(f("what's on my to do list"), ("list_todos", {}))
        self.assertEqual(f("tick off call mum"), ("complete_todo", {"text": "call mum"}))
        self.assertEqual(f("mark buy milk as done"), ("complete_todo", {"text": "buy milk"}))
        self.assertIsNone(f("check my email"))


class ScreenTimeTests(unittest.TestCase):
    def test_totals_cap_and_day_rollover(self):
        import datetime as dt
        from screen_time import ScreenTimeTracker, friendly_app_name, format_duration
        with tempfile.TemporaryDirectory() as d:
            day = [dt.date(2026, 12, 1)]
            st = ScreenTimeTracker(Path(d) / "st.json", today=lambda: day[0])
            st.record("VS Code", 5)
            st.record("VS Code", 500)              # capped: a long gap isn't screen time
            st.record("Chrome", 10)
            st.record(None, 5)
            self.assertEqual(st.top_today(), [("VS Code", 35.0), ("Chrome", 10.0)])
            st.save()
            day[0] = dt.date(2026, 12, 2)
            again = ScreenTimeTracker(Path(d) / "st.json", today=lambda: day[0])
            self.assertEqual(again.total_today(), 0)
            day[0] = dt.date(2026, 12, 1)
            self.assertEqual(again.total_today(), 45.0)
        self.assertEqual(friendly_app_name(r"C:\x\Code.exe"), "VS Code")
        self.assertEqual(friendly_app_name("blender.exe"), "Blender")
        self.assertIsNone(friendly_app_name("LockApp.exe"))
        self.assertEqual(format_duration(3 * 3600 + 7 * 60), "3h 07m")
        self.assertEqual(format_duration(30), "<1m")


class FocusSessionTests(unittest.TestCase):
    def test_runs_completes_once_and_counts(self):
        from focus_session import FocusSession
        t = [0.0]
        f = FocusSession(clock=lambda: t[0])
        self.assertFalse(f.active)
        f.start(25)
        t[0] = 60
        self.assertTrue(f.active)
        self.assertEqual(f.remaining_text(), "24:00")
        self.assertAlmostEqual(f.progress(), 60 / 1500)
        f.extend(5)
        t[0] = 1800
        self.assertTrue(f.poll())
        self.assertFalse(f.poll())
        self.assertFalse(f.active)
        self.assertEqual((f.sessions_today, f.minutes_today), (1, 30))
        f.start(50)
        t[0] += 600
        self.assertEqual(f.stop(), 10)              # cancelled: not a completed session
        self.assertEqual(f.sessions_today, 1)


class IcsCalendarTests(unittest.TestCase):
    ICS = "\r\n".join([
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT", "UID:a", "DTSTART:20261203T090000", "DTEND:20261203T093000",
        "SUMMARY:Stand\\, up", "LOCATION:https://meet.google.com/abc-defg-hij",
        "BEGIN:VALARM", "TRIGGER:-PT10M", "DESCRIPTION:alarm", "END:VALARM",
        "END:VEVENT",
        "BEGIN:VEVENT", "UID:w", "DTSTART:20261130T140000", "DURATION:PT1H",
        "RRULE:FREQ=WEEKLY;BYDAY=MO,TH;COUNT=4", "EXDATE:20261207T140000",
        "SUMMARY:Gym", "DESCRIPTION:Join https://us02web.zoom.us/j/123?pwd=x for",
        " the call", "END:VEVENT",
        "BEGIN:VEVENT", "UID:w", "RECURRENCE-ID:20261203T140000", "DTSTART:20261203T160000",
        "DTEND:20261203T170000", "SUMMARY:Gym (moved)", "END:VEVENT",
        "BEGIN:VEVENT", "UID:d", "DTSTART;VALUE=DATE:20261204", "DTEND;VALUE=DATE:20261206",
        "SUMMARY:Trip", "END:VEVENT",
        "BEGIN:VEVENT", "UID:x", "DTSTART:20261203T120000", "STATUS:CANCELLED",
        "SUMMARY:Gone", "END:VEVENT",
        "BEGIN:VEVENT", "UID:old", "DTSTART:20100101T080000", "DTEND:20100101T081500",
        "RRULE:FREQ=DAILY", "SUMMARY:Pills", "END:VEVENT",
        "END:VCALENDAR",
    ])

    def test_parse_expand_overrides(self):
        import datetime as dt
        from ics_calendar import parse_ics
        evs = parse_ics(self.ICS, dt.datetime(2026, 11, 30), dt.datetime(2026, 12, 11))
        named = [(e.title, e.start.strftime("%m-%d %H:%M")) for e in evs if e.title != "Pills"]
        self.assertEqual(named, [
            ("Gym", "11-30 14:00"),
            ("Stand, up", "12-03 09:00"),
            ("Gym (moved)", "12-03 16:00"),
            ("Trip", "12-04 00:00"),
            # 12-07 excluded by EXDATE; COUNT=4 counts it, so the series ends at 12-10
            ("Gym", "12-10 14:00"),
        ])
        stand = next(e for e in evs if e.title == "Stand, up")
        self.assertEqual(stand.join_url, "https://meet.google.com/abc-defg-hij")
        gym = next(e for e in evs if e.title == "Gym")
        self.assertEqual(gym.join_url, "https://us02web.zoom.us/j/123?pwd=x")
        self.assertEqual(gym.end - gym.start, dt.timedelta(hours=1))
        trip = next(e for e in evs if e.title == "Trip")
        self.assertTrue(trip.all_day)
        # a daily series started in 2010 still reaches the window
        self.assertEqual(sum(1 for e in evs if e.title == "Pills"), 11)

    def test_utc_and_tzid_convert_to_local(self):
        import datetime as dt
        from ics_calendar import _parse_dt
        got, all_day = _parse_dt("20261203T120000Z", {})
        want = dt.datetime(2026, 12, 3, 12, tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
        self.assertEqual((got, all_day), (want, False))
        got, _ = _parse_dt("20260701T120000", {"TZID": "America/New_York"})
        want = dt.datetime(2026, 7, 1, 16, tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
        self.assertEqual(got, want)
        got, _ = _parse_dt("20261203T120000", {"TZID": "India Standard Time"})   # unknown → local
        self.assertEqual(got, dt.datetime(2026, 12, 3, 12))

    def test_upcoming_and_countdown(self):
        import datetime as dt
        from ics_calendar import Event, upcoming, countdown_text, event_days
        now = dt.datetime(2026, 12, 3, 8, 50)
        e1 = Event(dt.datetime(2026, 12, 3, 9), dt.datetime(2026, 12, 3, 9, 30), "A")
        e2 = Event(dt.datetime(2026, 12, 4, 10), dt.datetime(2026, 12, 4, 11), "B")
        allday = Event(dt.datetime(2026, 12, 3), dt.datetime(2026, 12, 5), "T", all_day=True)
        past = Event(dt.datetime(2026, 12, 3, 7), dt.datetime(2026, 12, 3, 8), "P")
        self.assertEqual(upcoming([past, allday, e1, e2], now), [e1, e2])
        self.assertEqual(countdown_text(e1, now), "in 10m")
        self.assertEqual(countdown_text(e1, dt.datetime(2026, 12, 3, 9, 5)), "now")
        self.assertEqual(countdown_text(e2, now), "tomorrow 10:00")
        self.assertEqual(event_days([allday]), {dt.date(2026, 12, 3), dt.date(2026, 12, 4)})


class BeatTests(unittest.TestCase):
    def test_onsets_on_kicks_not_on_steady_level(self):
        from beat import BeatDetector
        bd = BeatDetector()
        beats = []
        t = 0.0
        for i in range(200):                    # 120 BPM kick over a quiet bed, 25 ms frames
            t = i * 0.025
            level = 0.8 if i % 20 == 0 else 0.15
            if bd.feed(level, t):
                beats.append(round(t, 3))
        self.assertGreaterEqual(len(beats), 8)
        gaps = {round(b - a, 2) for a, b in zip(beats, beats[1:])}
        self.assertEqual(gaps, {0.5})
        self.assertGreater(bd.pulse(beats[-1] + 0.01), 0.8)
        self.assertEqual(bd.pulse(beats[-1] + 0.3), 0.0)

        steady = BeatDetector()
        hits = sum(steady.feed(0.5, i * 0.025) for i in range(200))
        self.assertLessEqual(hits, 1)           # only the very first frame can count
        silent = BeatDetector()
        self.assertFalse(any(silent.feed(0.03, i * 0.025) for i in range(100)))

    def test_shared_beat_rate_limits_sampling(self):
        from beat import _SharedBeat
        calls, t = [], [0.0]
        sb = _SharedBeat(sampler=lambda: calls.append(1) or 0.9, clock=lambda: t[0])
        sb.poll(); sb.poll(); sb.poll()
        self.assertEqual(len(calls), 1)
        t[0] = 0.03
        pulse, _ = sb.poll()
        self.assertEqual(len(calls), 2)


class PetPackTests(unittest.TestCase):
    def test_discovery_and_registration(self):
        import animation
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "frog").mkdir()
            (root / "frog" / "idle.png").write_bytes(b"x")
            (root / "frog" / "pet.json").write_text('{"name": "Pixel  Frog", "emoji": "🐸"}', encoding="utf-8")
            (root / "noidle").mkdir()
            (root / "noidle" / "pet.json").write_text("{}", encoding="utf-8")
            (root / "Bad Name").mkdir()
            (root / "Bad Name" / "idle.png").write_bytes(b"x")
            (root / "Bad Name" / "pet.json").write_text("{}", encoding="utf-8")
            (root / "broken").mkdir()
            (root / "broken" / "idle.png").write_bytes(b"x")
            (root / "broken" / "pet.json").write_text("{nope", encoding="utf-8")
            (root / "goku").mkdir()
            (root / "goku" / "idle.png").write_bytes(b"x")
            (root / "goku" / "pet.json").write_text('{"name": "Imposter"}', encoding="utf-8")
            self.assertEqual(animation.discover_pet_packs(root),
                             {"frog": "Pixel Frog 🐸", "goku": "Imposter"})
            before = dict(animation.PET_TYPES)
            try:
                animation.register_pet_packs(root)
                self.assertEqual(animation.PET_TYPES["frog"], "Pixel Frog 🐸")
                self.assertEqual(animation.PET_TYPES["goku"], before["goku"])   # built-ins win
            finally:
                animation.PET_TYPES.clear(); animation.PET_TYPES.update(before)
                animation.PET_PACKS.pop("frog", None)


class IslandEventReactionTests(unittest.TestCase):
    def test_reward_and_focus_quiet(self):
        from pet_care import CareStats, xp_for_level
        c = CareStats()
        c.xp = xp_for_level(2) - 5
        self.assertEqual(c.reward(20, happiness=10), ["level_up"])
        self.assertEqual(c.reward(-50), [])          # never takes XP away

        from pet_manager import PetManager
        from island_events import island_bus
        pm = PetManager.instance()
        island_bus().emit("focus_start", "25 minute focus")
        self.assertTrue(pm._focus_quiet)
        island_bus().emit("focus_done", "25 minutes")
        self.assertFalse(pm._focus_quiet)


try:
    import keyboard  # noqa: F401  (JARVIS dependency; stubbed when absent)
except ImportError:
    sys.modules["keyboard"] = type(sys)("keyboard")


class ReminderParseTests(unittest.TestCase):
    NOW = None

    def setUp(self):
        import datetime as dt
        self.dt = dt
        self.now = dt.datetime(2026, 12, 3, 14, 0)          # a Thursday afternoon

    def p(self, text):
        from reminders import parse_reminder
        return parse_reminder(text, self.now)

    def test_phrases(self):
        D = self.dt.datetime
        cases = {
            "to call mum tomorrow at 5pm": ("call mum", D(2026, 12, 4, 17, 0), None),
            "to stretch in 20 minutes": ("stretch", D(2026, 12, 3, 14, 20), None),
            "in half an hour to check the oven": ("check the oven", D(2026, 12, 3, 14, 30), None),
            "to check the build in an hour and a half": ("check the build", D(2026, 12, 3, 15, 30), None),
            "to call dad at 5": ("call dad", D(2026, 12, 3, 17, 0), None),          # next 5 o'clock
            "to pay rent on monday": ("pay rent", D(2026, 12, 7, 9, 0), None),
            "to water plants tonight": ("water plants", D(2026, 12, 3, 20, 0), None),
            "at lunch time to eat": ("eat", D(2026, 12, 4, 12, 30), None),
            "to sleep at 23:15": ("sleep", D(2026, 12, 3, 23, 15), None),
            "to take pills every day at 8am": ("take pills", D(2026, 12, 4, 8, 0), "daily"),
            "every weekday at 9 to stand up": ("stand up", D(2026, 12, 4, 9, 0), "weekdays"),
            "every friday at 4:30 to submit timesheet": ("submit timesheet", D(2026, 12, 4, 16, 30), "weekly"),
            "to buy milk": ("buy milk", None, None),
        }
        for text, want in cases.items():
            self.assertEqual(self.p(text), want, text)

    def test_next_occurrence_skips_weekends(self):
        from reminders import next_occurrence
        fri = self.dt.datetime(2026, 12, 4, 9, 0)
        self.assertEqual(next_occurrence(fri, "weekdays", fri), self.dt.datetime(2026, 12, 7, 9, 0))
        self.assertEqual(next_occurrence(fri, "daily", fri + self.dt.timedelta(days=3)),
                         self.dt.datetime(2026, 12, 8, 9, 0))


class ReminderStoreTests(unittest.TestCase):
    def test_due_repeat_missed_cancel_and_persist(self):
        import datetime as dt
        from reminders import ReminderStore
        now = dt.datetime(2026, 12, 3, 14, 0)
        with tempfile.TemporaryDirectory() as d:
            st = ReminderStore(Path(d) / "r.json")
            st.add("pills", dt.datetime(2026, 12, 3, 8, 0), "daily")
            st.add("call", dt.datetime(2026, 12, 3, 13, 59, 30))
            st.add("later", dt.datetime(2026, 12, 5, 9, 0))
            fired = st.pop_due(now)
            self.assertEqual([(r["message"], r["late"]) for r in fired], [("pills", True), ("call", False)])
            self.assertEqual(st.pop_due(now), [])
            again = ReminderStore(Path(d) / "r.json")
            self.assertEqual([(r["message"], dt.datetime.fromtimestamp(r["due"])) for r in again.upcoming()],
                             [("pills", dt.datetime(2026, 12, 4, 8, 0)), ("later", dt.datetime(2026, 12, 5, 9, 0))])
            self.assertEqual(again.cancel("LATER")["message"], "later")
            self.assertIsNone(again.cancel("nothing like it"))

    def test_routines_run_once_a_day_on_schedule(self):
        import datetime as dt
        from reminders import RoutineStore, ReminderStore, Scheduler
        with tempfile.TemporaryDirectory() as d:
            rs = RoutineStore(Path(d) / "ro.json")
            self.assertIn("morning", rs.names())                    # sensible default
            rs.save_routine("Evening routine", ["dim lights", "play lofi"], at="18:00", days="weekdays")
            ran, fired = [], []
            sch = Scheduler(ReminderStore(Path(d) / "r.json"), rs, fired.append, ran.append)
            sch.tick(dt.datetime(2026, 12, 3, 17, 59))
            sch.tick(dt.datetime(2026, 12, 3, 18, 1))
            sch.tick(dt.datetime(2026, 12, 3, 18, 5))
            sch.tick(dt.datetime(2026, 12, 5, 18, 1))               # Saturday: not a weekday
            sch.tick(dt.datetime(2026, 12, 7, 20, 0))               # Monday, but 2h late: skipped
            self.assertEqual(ran, ["evening"])
            self.assertEqual(RoutineStore(Path(d) / "ro.json").get("evening")["steps"], ["dim lights", "play lofi"])


class JarvisAssistantIntentTests(unittest.TestCase):
    def test_intents_win_over_time_catch_all(self):
        from brain.intent import try_fast_intent as f
        self.assertEqual(f("remind me to call mum tomorrow at 5pm"),
                         ("set_reminder", {"request": "to call mum tomorrow at 5pm"}))
        self.assertEqual(f("remind me at lunch time to eat")[0], "set_reminder")
        self.assertEqual(f("add update the date to my to-do list"), ("add_todo", {"text": "update the date"}))
        self.assertEqual(f("what are my reminders"), ("list_reminders", {}))
        self.assertEqual(f("cancel my reminder to call mum"), ("cancel_reminder", {"text": "call mum"}))
        self.assertEqual(f("run my morning routine"), ("run_routine", {"name": "morning"}))
        self.assertEqual(f("summarize this page"), ("summarize_screen", {}))
        self.assertEqual(f("what time is it"), ("get_time", {}))


class ConfirmationTests(unittest.TestCase):
    def test_yes_no(self):
        from safety import parse_yes_no
        self.assertTrue(parse_yes_no("yes please"))
        self.assertTrue(parse_yes_no("okay do it"))
        self.assertFalse(parse_yes_no("no"))
        self.assertFalse(parse_yes_no("yes, no wait, cancel"))   # any no wins
        self.assertIsNone(parse_yes_no("I know"))                # 'no' inside a word
        self.assertIsNone(parse_yes_no(""))

    def test_island_reply_round_trip(self):
        import json
        import socket
        import pet_bridge
        sent = []
        orig = pet_bridge.notify
        pet_bridge.notify = lambda ev, text="": sent.append((ev, text))
        try:
            req = pet_bridge.ConfirmRequest("Delete report.docx?")
            ev, payload = sent[0]
            data = json.loads(payload)
            self.assertEqual((ev, data["q"]), ("confirm", "Delete report.docx?"))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(json.dumps({"id": "someone-else", "approved": True}).encode(), ("127.0.0.1", data["port"]))
                s.sendto(json.dumps({"id": data["id"], "approved": True}).encode(), ("127.0.0.1", data["port"]))
            got = [req.poll() for _ in range(4)]
            self.assertIn(True, got)
            self.assertEqual(got.index(True), 1)                # the stranger's reply is ignored
            req.close(True)
            self.assertEqual(sent[-1][0], "confirm_done")
        finally:
            pet_bridge.notify = orig


class SummarizeScreenTests(unittest.TestCase):
    def test_text_goes_to_llm_and_little_text_falls_back(self):
        try:
            from control import vision
        except Exception as e:                                   # heavy optional deps
            self.skipTest(f"vision deps unavailable: {e}")
        calls = []
        orig = (vision._ocr_active_window, vision.summarize_text, vision.describe_screen,
                vision.ensure_desktop_attached, vision.trigger_scan_animation, vision._active_window_title)
        try:
            vision.ensure_desktop_attached = lambda: None
            vision.trigger_scan_animation = lambda **k: None
            vision._active_window_title = lambda: "News – Browser"
            vision.describe_screen = lambda: "a video is playing"
            vision.summarize_text = lambda title, text: calls.append((title, len(text))) or "It is about X."
            vision._ocr_active_window = lambda: ["A long article line about something"] * 10
            self.assertEqual(vision.summarize_screen(), "It is about X.")
            self.assertEqual(calls[0][0], "News – Browser")
            vision._ocr_active_window = lambda: ["Play", "Pause"]
            self.assertEqual(vision.summarize_screen(), "a video is playing")
        finally:
            (vision._ocr_active_window, vision.summarize_text, vision.describe_screen,
             vision.ensure_desktop_attached, vision.trigger_scan_animation, vision._active_window_title) = orig


class ClimbCommandTests(unittest.TestCase):
    def setUp(self):
        from window_surfaces import Surface
        self.Surface = Surface
        self.mc = MovementController(follow_cursor=False)
        self.mc._last_pet_size = SIZE
        _, _, self.floor = self.mc._bounds_at(200, 300, SIZE)
        self.top = self.floor - 250
        self.mc.surface_provider = lambda: self.windows

    def _place(self, x):
        self.mc.set_position(x, self.floor, SIZE)
        self.mc._transition(PetState.IDLE)

    def _run(self, seconds):
        for _ in range(int(seconds / DT)):
            self.mc.update(DT, pet_size=SIZE)
            if self.mc.is_perched:
                return True
        return False

    def test_far_window_walk_there_then_climb(self):
        self.windows = [self.Surface(1, 600, self.top, 600, 860)]
        self._place(0)
        self.assertEqual(self.mc.climb_now(), "walk")
        self.assertEqual(self.mc.state, PetState.WALK_RIGHT)
        self.assertTrue(self._run(20), "should reach the window and hop on")
        self.assertAlmostEqual(self.mc.y, MovementController._stand_y(self.windows[0], SIZE), delta=1)

    def test_close_window_hops_straight_up(self):
        self.windows = [self.Surface(1, 50, self.top, 50, 500)]
        self._place(200)
        self.assertEqual(self.mc.climb_now(), "hop")
        self.assertTrue(self._run(5))

    def test_maximized_window_explains(self):
        self.windows = [self.Surface(1, 0, 0, 0, 1500)]       # top edge at the screen top
        self._place(200)
        self.assertEqual(self.mc.climb_now(), "too_high")
        self.windows = []
        self.assertEqual(self.mc.climb_now(), "no_windows")

    def test_drag_cancels_pending_climb(self):
        self.windows = [self.Surface(1, 600, self.top, 600, 860)]
        self._place(0)
        self.mc.climb_now()
        self.mc.start_drag(100, 100)
        self.assertIsNone(self.mc._climb_target)


if __name__ == "__main__":
    unittest.main()
