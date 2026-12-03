"""
Phase 4 Network Widgets for Origin Island (M5 — all off by default, via FetchManager):
  • #1 Live sports scores (cricket / football score parser + wicket/goal alert)
  • #2 Stock / crypto ticker (CoinGecko public API + price-cross alerts)
  • #4 Prayer / reminder times (Aladhan API + next prayer countdown)
  • #8 Phone / earbuds battery (PnP Bluetooth battery query)
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from island_events import island_bus
from island_fetch import shared_fetch


def _http_get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 6.0) -> Any:
    hdrs = {"User-Agent": "OriginIsland/1.0", **(headers or {})}
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


# ── #1 Live Sports Scores ────────────────────────────────────────────────────

def parse_cricapi_match(match_obj: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize CricAPI match dict -> {name, status, score_text, wickets}."""
    name = str(match_obj.get("name", "Cricket Match"))
    status = str(match_obj.get("status", ""))
    scores = match_obj.get("score") or []
    parts = []
    wickets = 0
    for s in scores[:2]:
        r = s.get("r", 0)
        w = int(s.get("w", 0) or 0)
        o = s.get("o", 0)
        wickets += w
        parts.append(f"{r}/{w} ({o})")
    return {"name": name, "status": status, "score_text": " vs ".join(parts) or status, "wickets": wickets}


class SportsFeedService:
    """Tracks live match state and emits pet cheer event on wicket/goal."""

    def __init__(self) -> None:
        self.latest: Optional[Dict[str, Any]] = None
        self._last_wickets: Optional[int] = None

    def update_from_match(self, match_obj: Dict[str, Any]) -> bool:
        parsed = parse_cricapi_match(match_obj)
        event_hit = self._last_wickets is not None and parsed["wickets"] > self._last_wickets
        self._last_wickets = parsed["wickets"]
        self.latest = parsed
        if event_hit:
            island_bus().emit("sports_highlight", f"{parsed['name']}: {parsed['score_text']}")
        return event_hit


def fetch_cricapi_live(api_key: str, teams: List[str]) -> Optional[Dict[str, Any]]:
    """Return the first live CricAPI match involving a favourite team (or any live match)."""
    data = _http_get_json(f"https://api.cricapi.com/v1/currentMatches?apikey={urllib.parse.quote(api_key)}&offset=0")
    matches = [m for m in (data or {}).get("data", []) or [] if m.get("matchStarted") and not m.get("matchEnded")]
    fav = [t.lower() for t in teams or []]
    for m in matches:
        names = " ".join(m.get("teams") or []).lower() + " " + str(m.get("name", "")).lower()
        if not fav or any(t in names for t in fav):
            return m
    return None


def fetch_football_live(api_key: str, teams: List[str]) -> Optional[Dict[str, Any]]:
    """football-data.org live match -> {name, score_text, goals} for a favourite team."""
    data = _http_get_json("https://api.football-data.org/v4/matches?status=LIVE", headers={"X-Auth-Token": api_key})
    fav = [t.lower() for t in teams or []]
    for m in (data or {}).get("matches", []) or []:
        home = (m.get("homeTeam") or {}).get("shortName") or (m.get("homeTeam") or {}).get("name", "Home")
        away = (m.get("awayTeam") or {}).get("shortName") or (m.get("awayTeam") or {}).get("name", "Away")
        if fav and not any(t in f"{home} {away}".lower() for t in fav):
            continue
        ft = (m.get("score") or {}).get("fullTime") or {}
        hg, ag = int(ft.get("home") or 0), int(ft.get("away") or 0)
        return {"name": f"{home} v {away}", "score_text": f"{hg}-{ag}", "goals": hg + ag}
    return None


# ── #2 Stock / Crypto Ticker (CoinGecko, no key) ─────────────────────────────

def fetch_coingecko_prices(coin_ids: List[str], vs_currency: str = "usd") -> Dict[str, float]:
    ids_str = ",".join(c.strip().lower() for c in coin_ids if c.strip())
    if not ids_str:
        return {}
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={urllib.parse.quote(ids_str)}&vs_currencies={urllib.parse.quote(vs_currency)}"
    data = _http_get_json(url)
    out: Dict[str, float] = {}
    for cid, vals in (data or {}).items():
        if isinstance(vals, dict) and vs_currency in vals:
            out[cid] = float(vals[vs_currency])
    return out


class TickerService:
    """Holds latest crypto/stock prices and checks price-cross thresholds."""

    def __init__(self) -> None:
        self.prices: Dict[str, float] = {}

    def check_alerts(self, new_prices: Dict[str, float], thresholds: Dict[str, float]) -> List[Tuple[str, float]]:
        crossed: List[Tuple[str, float]] = []
        for sym, price in new_prices.items():
            prev = self.prices.get(sym)
            target = thresholds.get(sym)
            if prev is not None and target is not None:
                if (prev < target <= price) or (prev > target >= price):
                    crossed.append((sym, price))
        self.prices.update(new_prices)
        return crossed

    def poll_crypto_async(self, coin_ids: List[str], on_done=None) -> None:
        shared_fetch().fetch_async(
            f"ticker:{','.join(coin_ids)}",
            lambda: fetch_coingecko_prices(coin_ids),
            ttl_seconds=300.0,
            on_done=lambda p: (self.prices.update(p), on_done(p) if on_done else None),
        )


# ── #4 Prayer / Reminder Times (Aladhan API) ─────────────────────────────────

def fetch_aladhan_timings(city: str, country: str = "") -> Dict[str, str]:
    q = urllib.parse.urlencode({"city": city, "country": country, "method": 2})
    data = _http_get_json(f"https://api.aladhan.com/v1/timingsByCity?{q}")
    timings = (data or {}).get("data", {}).get("timings", {})
    keys = ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha")
    return {k: str(timings[k]).split()[0] for k in keys if k in timings}


def next_prayer_countdown(timings: Dict[str, str], now_dt: Optional[datetime] = None) -> Optional[Tuple[str, int]]:
    """Return (prayer_name, minutes_until) for the next prayer today."""
    if not timings:
        return None
    now = datetime.now() if now_dt is None else now_dt
    candidates: List[Tuple[int, str]] = []
    for name, hhmm in timings.items():
        try:
            hh, mm = map(int, hhmm.split(":")[:2])
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            diff_min = int((target - now).total_seconds() // 60)
            if diff_min >= 0:
                candidates.append((diff_min, name))
        except Exception:
            continue
    if not candidates:
        return None
    mins, name = min(candidates)
    return name, mins


# ── #8 Phone / Earbuds Bluetooth Battery ─────────────────────────────────────

def query_bluetooth_battery_windows() -> List[Tuple[str, int]]:
    """Query Bluetooth battery levels via PowerShell PnP property (Windows only)."""
    if os.name != "nt":
        return []
    ps = (
        "Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction SilentlyContinue | "
        "ForEach-Object { "
        "$p = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue; "
        "if ($p -and $p.Data -ne $null) { Write-Output ($_.FriendlyName + '|' + $p.Data) } }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=4.0, creationflags=0x08000000,
        )
        out: List[Tuple[str, int]] = []
        for line in res.stdout.splitlines():
            if "|" in line:
                name, pct = line.rsplit("|", 1)
                out.append((name.strip(), int(pct.strip())))
        return out
    except Exception:
        return []


class FeedsMixin:
    """Mixed into OriginIsland for M5 network widgets (lazy, off by default)."""

    def _init_feeds(self) -> None:
        self.sports_feed = SportsFeedService()
        self.ticker_service = TickerService()
        self.prayer_timings: Dict[str, str] = {}
        self.bt_batteries: List[Tuple[str, int]] = []

    # ── Lazy polling (called once per second from WidgetsMixin._tick_widgets) ──

    def _tick_feeds(self, n: int) -> None:
        cfg = getattr(self, "_widget_cfg", None)
        if cfg is None:
            return

        # #1 Live sports: 30 s while a match is live, otherwise every 10 min
        if cfg("sports", "enabled", False):
            live = getattr(self, "_sports_live", False)
            every = 30 if live else int(cfg("sports", "refresh_sec", 600) or 600)
            if n % max(30, every) == 3:
                teams = list(cfg("sports", "teams", []) or [])
                cric_key = str(cfg("sports", "cricapi_key", "") or os.environ.get("CRICAPI_KEY", ""))
                fb_key = str(cfg("sports", "football_key", "") or os.environ.get("FOOTBALL_DATA_KEY", ""))

                def _fetch():
                    out = {}
                    if cric_key:
                        out["cricket"] = fetch_cricapi_live(cric_key, teams)
                    if fb_key:
                        out["football"] = fetch_football_live(fb_key, teams)
                    return out

                shared_fetch().fetch_async("sports:live", _fetch, ttl_seconds=25.0, on_done=self._on_sports)

        # #2 Crypto ticker
        if cfg("ticker", "enabled", False):
            every = int(cfg("ticker", "refresh_sec", 300) or 300)
            if n % max(30, every) == 1:
                coins = list(cfg("ticker", "coins", ["bitcoin", "ethereum"]) or ["bitcoin"])
                alerts = dict(cfg("ticker", "alerts", {}) or {})

                def _on_prices(prices: Dict[str, float], _alerts=alerts) -> None:
                    # poll_crypto_async already merged prices; compare against the previous snapshot
                    for sym, price in self._ticker_check(prices, _alerts):
                        if hasattr(self, "show_notification"):
                            self.show_notification("Ticker", f"{sym.title()} crossed alert", f"Now {price:,.2f}", force=True)

                self.ticker_service.poll_crypto_async(coins, on_done=_on_prices)

        # #4 Prayer / reminder times: fetch once a day, countdown offline
        if cfg("prayer", "enabled", False):
            today = datetime.now().strftime("%Y-%m-%d")
            if getattr(self, "_prayer_day", None) != today and n % 30 == 1:
                loc = ""
                try:
                    loc = self._settings.get("weather_location", "") if getattr(self, "_settings", None) else ""
                except Exception:
                    loc = ""
                parts = [x.strip() for x in (loc or "").split(",") if x.strip()]
                city = parts[0] if parts else "Mecca"
                country = parts[-1] if len(parts) > 1 else ""

                def _on_timings(t: Dict[str, str], _day=today) -> None:
                    if t:
                        self.prayer_timings = t
                        self._prayer_day = _day

                shared_fetch().fetch_async(f"prayer:{city}:{today}", lambda: fetch_aladhan_timings(city, country),
                                           ttl_seconds=6 * 3600, on_done=_on_timings)
            self._update_prayer_activity()

        # #8 Bluetooth battery
        if cfg("bluetooth_battery", "enabled", False):
            every = int(cfg("bluetooth_battery", "refresh_sec", 60) or 60)
            if n % max(30, every) == 2:
                def _on_batt(rows) -> None:
                    self.bt_batteries = list(rows or [])
                shared_fetch().fetch_async("bt:battery", query_bluetooth_battery_windows,
                                           ttl_seconds=float(every), on_done=_on_batt)

    def _ticker_check(self, prices: Dict[str, float], alerts: Dict[str, float]) -> List[Tuple[str, float]]:
        prev = getattr(self, "_ticker_prev", {})
        crossed = []
        for sym, price in prices.items():
            target = alerts.get(sym)
            old = prev.get(sym)
            if target is not None and old is not None and ((old < target <= price) or (old > target >= price)):
                crossed.append((sym, price))
        self._ticker_prev = dict(prices)
        return crossed

    def _update_prayer_activity(self) -> None:
        am = getattr(self, "activity_manager", None)
        if am is None:
            return
        nxt = next_prayer_countdown(self.prayer_timings)
        if nxt is None or nxt[1] > 30:
            am.remove("prayer:next")
            return
        name, mins = nxt
        from island_activities import Activity

        class _PrayerActivity(Activity):
            icon = "prayer"

            def accent_rgb(self):
                return (191, 90, 242)

            def progress_value(self):
                return max(0.0, min(1.0, mins / 30.0))

            def value_text(self):
                return f"{mins}m" if mins > 0 else "Now"

        am.register(_PrayerActivity(id="prayer:next", priority=55, title=name))

    def _on_sports(self, res) -> None:
        am = getattr(self, "activity_manager", None)
        res = res or {}
        cric, foot = res.get("cricket"), res.get("football")
        self._sports_live = bool(cric or foot)
        highlight = None
        if cric:
            if self.sports_feed.update_from_match(cric):
                highlight = "Wicket! 🏏"
            info = self.sports_feed.latest
            title, value = info["name"], info["score_text"].split(" vs ")[-1]
        elif foot:
            prev = getattr(self, "_last_goals", None)
            if prev is not None and foot["goals"] > prev:
                highlight = "GOAL! ⚽"
                island_bus().emit("sports_highlight", f"{foot['name']} {foot['score_text']}")
            self._last_goals = foot["goals"]
            title, value = foot["name"], foot["score_text"]
        else:
            if am is not None:
                am.remove("sports:live")
            return
        if am is not None:
            from island_activities import Activity

            class _SportsActivity(Activity):
                icon = "sports"

                def accent_rgb(self):
                    return (255, 214, 10)

                def value_text(self):
                    return value

                def pulsing(self):
                    return pulse_until > __import__("time").monotonic()

            import time as _t
            pulse_until = _t.monotonic() + (6.0 if highlight else 0.0)
            am.register(_SportsActivity(id="sports:live", priority=65, title=title))
        if highlight and hasattr(self, "show_notification"):
            self.show_notification("Live score", highlight, f"{title}  {value}", force=True)
