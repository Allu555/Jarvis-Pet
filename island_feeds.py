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
            island_bus().emit("sports_highlight", parsed)
        return event_hit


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
