import time

from island_activities import ActivityManager
from island_notify import CallActivity, DeliveryActivity
from island_productivity import ProductivityMixin
from island_widgets import DeadlineActivity, DeadlineItem, TimerActivity, TimerItem


def test_timer_activity_visuals():
    now = time.time()
    act = TimerActivity(TimerItem("1", "Tea", 180, now + 90))
    assert 0.45 < act.progress_value() < 0.55
    assert act.value_text().startswith("1:")
    assert not act.pulsing()


def test_deadline_activity_urgency():
    act = DeadlineActivity(DeadlineItem("Exam", time.time() + 1800))
    assert act.pulsing()
    assert act.accent_rgb() == (255, 55, 95)


def test_call_activity_expires():
    act = CallActivity("Mom")
    assert act.expires_at is not None
    assert act.is_expired(time.monotonic() + 60)


def test_delivery_value_text():
    assert DeliveryActivity("1", "Pizza", 25).value_text() in ("25m", "24m")


def test_manager_ranks_call_first():
    am = ActivityManager()
    am.register(TimerActivity(TimerItem("1", "Tea", 60, time.time() + 60)))
    am.register(CallActivity("Mom"))
    assert am.top().id == "call:active"


class _Router(ProductivityMixin):
    def __init__(self):
        self._start_menu_apps = {"spotify": "spotify.lnk", "graphics settings": "g.lnk"}
        self.started = []

    def start_named_timer(self, text):
        self.started.append(text)
        return None


def test_router_greeting_does_not_launch_app():
    r = _Router()
    assert r.route_quick_command("hi")[0] == "jarvis"


def test_router_long_sentence_goes_to_jarvis():
    r = _Router()
    kind, _ = r.route_quick_command("what did I do in the last 5 min of the meeting")
    assert kind == "jarvis"
    assert r.started == []


def test_router_math_and_prefix():
    r = _Router()
    assert r.route_quick_command("2+3*4") == ("math", "= 14")
    assert r.route_quick_command("> hello")[0] == "jarvis"


def test_spotify_unconfigured_fallback():
    from island_visuals import SpotifyQueueService
    svc = SpotifyQueueService()
    assert not svc.configured()
    assert svc.fetch_up_next() == ([], SpotifyQueueService.FALLBACK)


def test_football_goal_detection(monkeypatch):
    import island_feeds
    data = {"matches": [{"homeTeam": {"shortName": "ARS"}, "awayTeam": {"shortName": "CHE"},
                         "score": {"fullTime": {"home": 2, "away": 1}}}]}
    monkeypatch.setattr(island_feeds, "_http_get_json", lambda *a, **k: data)
    m = island_feeds.fetch_football_live("k", ["arsenal", "ars"])
    assert m == {"name": "ARS v CHE", "score_text": "2-1", "goals": 3}
    assert island_feeds.fetch_football_live("k", ["liverpool"]) is None


def test_sports_highlight_emits_string():
    from island_events import island_bus
    from island_feeds import SportsFeedService
    seen = []
    island_bus().event.connect(lambda k, t: seen.append((k, t)))
    svc = SportsFeedService()
    svc.update_from_match({"name": "IND v AUS", "score": [{"r": 100, "w": 1, "o": 10}]})
    assert svc.update_from_match({"name": "IND v AUS", "score": [{"r": 104, "w": 2, "o": 11}]})
    assert any(k == "sports_highlight" and isinstance(t, str) for k, t in seen)
