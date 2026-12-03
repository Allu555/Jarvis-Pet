"""Headless tests for throw physics, smart reactions and the JARVIS pet bridge.

Run:  python -m unittest tests.test_new_features -v
"""

import os
import sys
import time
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
    """Fake a fast drag ending in a release (uses real timestamps)."""
    x, y = start
    mc.start_drag(x, y)
    for _ in range(frames):
        time.sleep(0.01)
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


if __name__ == "__main__":
    unittest.main()
