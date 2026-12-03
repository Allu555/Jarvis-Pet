"""
Read-only calendar from a private iCal (.ics) link.

Google Calendar, Outlook and Apple Calendar can all publish a secret .ics
address, so this needs no sign-in. The link is a secret: it is stored only in
``%APPDATA%\\PixelPet\\calendar.json``, never in the repo's settings.json.

Supports what real calendars use day to day: UTC / TZID / floating times,
all-day events, DURATION, RRULE (DAILY / WEEKLY+BYDAY / MONTHLY / YEARLY with
INTERVAL, COUNT, UNTIL), EXDATE, moved occurrences (RECURRENCE-ID) and
cancelled events. Times come back as naive *local* datetimes.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:          # pragma: no cover
    ZoneInfo = None

MAX_STEPS = 200_000          # safety cap on recurrence iterations
_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_JOIN_RE = re.compile(
    r"https://[^\s\"'<>\\]*(?:meet\.google\.com|zoom\.us|teams\.microsoft\.com|teams\.live\.com|webex\.com|whereby\.com|meet\.jit\.si)[^\s\"'<>\\]*",
    re.IGNORECASE)


@dataclass
class Event:
    start: _dt.datetime
    end: _dt.datetime
    title: str
    all_day: bool = False
    location: str = ""
    join_url: str = ""
    uid: str = ""


# ── low-level parsing ────────────────────────────────────────────────────────

def _unfold(text: str) -> List[str]:
    lines: List[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split_prop(line: str) -> Tuple[str, Dict[str, str], str]:
    # NAME;PARAM=a;PARAM2="b:c":value  (a colon inside quotes is not the separator)
    in_q = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_q = not in_q
        elif ch == ":" and not in_q:
            head, value = line[:i], line[i + 1:]
            break
    else:
        return line.upper(), {}, ""
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _unescape(v: str) -> str:
    return (v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\"))


def _to_local(dt: _dt.datetime) -> _dt.datetime:
    """Aware → naive local; naive (floating) stays as is."""
    if dt.tzinfo is None:
        return dt
    return dt.astimezone().replace(tzinfo=None)


def _parse_dt(value: str, params: Dict[str, str]) -> Tuple[_dt.datetime, bool]:
    """Returns (naive local datetime, is_all_day)."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        d = _dt.datetime.strptime(value[:8], "%Y%m%d")
        return d, True
    utc = value.endswith("Z")
    dt = _dt.datetime.strptime(value.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    if utc:
        return _to_local(dt.replace(tzinfo=_dt.timezone.utc)), False
    tzid = params.get("TZID")
    if tzid and ZoneInfo is not None:
        try:
            return _to_local(dt.replace(tzinfo=ZoneInfo(tzid))), False
        except Exception:
            pass                    # Windows-style names etc.: treat as local
    return dt, False


def _parse_duration(v: str) -> Optional[_dt.timedelta]:
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", v.strip())
    if not m:
        return None
    sign, wk, d, h, mi, s = m.groups()
    td = _dt.timedelta(weeks=int(wk or 0), days=int(d or 0), hours=int(h or 0),
                       minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == "-" else td


def _find_join_url(props: Dict[str, str]) -> str:
    for key in ("X-GOOGLE-CONFERENCE", "LOCATION", "DESCRIPTION", "URL"):
        m = _JOIN_RE.search(props.get(key, ""))
        if m:
            return m.group(0).rstrip(".,);")
    url = props.get("URL", "").strip()
    return url if url.startswith("https://") else ""


# ── recurrence ──────────────────────────────────────────────────────────────

def _add_months(d: _dt.datetime, months: int) -> Optional[_dt.datetime]:
    y, m = divmod(d.month - 1 + months, 12)
    try:
        return d.replace(year=d.year + y, month=m + 1)
    except ValueError:
        return None                 # e.g. the 31st in a 30-day month: skipped (RFC behaviour)


def _expand(start: _dt.datetime, rrule: str, until_window: _dt.datetime,
            keep_from: _dt.datetime) -> List[_dt.datetime]:
    rule = dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)
    freq = rule.get("FREQ", "").upper()
    interval = max(1, int(rule.get("INTERVAL", "1") or 1))
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = None
    if rule.get("UNTIL"):
        try:
            until, _ = _parse_dt(rule["UNTIL"], {})
            if len(rule["UNTIL"]) == 8:
                until = until + _dt.timedelta(days=1) - _dt.timedelta(seconds=1)
        except ValueError:
            until = None
    limit = until_window if until is None else min(until, until_window)

    out: List[_dt.datetime] = []
    n = 0                           # occurrences so far (COUNT includes ones before the window)

    def emit(d: _dt.datetime) -> bool:
        nonlocal n
        if count is not None and n >= count:
            return False
        if d > limit or n >= MAX_STEPS:
            return False
        n += 1
        if d >= keep_from:
            out.append(d)
        return True

    if freq == "DAILY":
        d = start
        while emit(d):
            d += _dt.timedelta(days=interval)
    elif freq == "WEEKLY":
        days = sorted(_WEEKDAYS[x[-2:]] for x in rule.get("BYDAY", "").split(",") if x[-2:] in _WEEKDAYS)
        if not days:
            days = [start.weekday()]
        week0 = start - _dt.timedelta(days=start.weekday())
        k = 0
        while True:
            week = week0 + _dt.timedelta(weeks=k * interval)
            if week > limit:
                break
            stop = False
            for wd in days:
                d = week + _dt.timedelta(days=wd)
                if d < start:
                    continue
                if not emit(d):
                    stop = True
                    break
            if stop:
                break
            k += 1
    elif freq == "MONTHLY":
        k = 0
        while True:
            d = _add_months(start, k * interval)
            k += 1
            if d is None:
                if k > 1200:
                    break
                continue
            if not emit(d):
                break
    elif freq == "YEARLY":
        k = 0
        while k < 1000:
            d = _add_months(start, 12 * k * interval)
            k += 1
            if d is None:
                continue
            if not emit(d):
                break
    else:
        out.append(start)
    return out


# ── public API ───────────────────────────────────────────────────────────────

def parse_ics(text: str, window_start: _dt.datetime, window_end: _dt.datetime) -> List[Event]:
    """All event occurrences overlapping [window_start, window_end), sorted by start."""
    raw_events: List[Tuple[Dict[str, str], Dict[str, Dict[str, str]], List[Tuple[str, Dict[str, str]]]]] = []
    cur = None
    depth_other = 0
    for line in _unfold(text):
        name, params, value = _split_prop(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            cur = ({}, {}, [])
            depth_other = 0
            continue
        if cur is None:
            continue
        if name == "BEGIN":                 # VALARM etc. inside an event
            depth_other += 1
            continue
        if name == "END":
            if depth_other:
                depth_other -= 1
                continue
            if value.upper() == "VEVENT":
                raw_events.append(cur)
                cur = None
            continue
        if depth_other:
            continue
        props, pparams, exdates = cur
        if name == "EXDATE":
            for v in value.split(","):
                exdates.append((v, params))
        elif name not in props:
            props[name] = value
            pparams[name] = params

    # Moved / changed single occurrences
    overrides = set()
    for props, pparams, _ in raw_events:
        if "RECURRENCE-ID" in props:
            try:
                rid, _ = _parse_dt(props["RECURRENCE-ID"], pparams["RECURRENCE-ID"])
                overrides.add((props.get("UID", ""), rid))
            except ValueError:
                pass

    events: List[Event] = []
    for props, pparams, exdates in raw_events:
        if props.get("STATUS", "").upper() == "CANCELLED" or "DTSTART" not in props:
            continue
        try:
            start, all_day = _parse_dt(props["DTSTART"], pparams["DTSTART"])
        except ValueError:
            continue
        if "DTEND" in props:
            try:
                end, _ = _parse_dt(props["DTEND"], pparams["DTEND"])
            except ValueError:
                end = start
        elif "DURATION" in props:
            end = start + (_parse_duration(props["DURATION"]) or _dt.timedelta())
        else:
            end = start + (_dt.timedelta(days=1) if all_day else _dt.timedelta())
        length = max(_dt.timedelta(), end - start)

        uid = props.get("UID", "")
        title = _unescape(props.get("SUMMARY", "")).strip() or "(No title)"
        location = _unescape(props.get("LOCATION", "")).strip()
        join = _find_join_url({k: _unescape(v) for k, v in props.items()})

        if "RRULE" in props and "RECURRENCE-ID" not in props:
            starts = _expand(start, props["RRULE"], window_end, window_start - length)
            skip = set()
            for v, prm in exdates:
                try:
                    skip.add(_parse_dt(v, prm)[0])
                except ValueError:
                    pass
            starts = [s for s in starts if s not in skip and (uid, s) not in overrides]
        else:
            starts = [start]

        for s in starts:
            e = s + length
            if e > window_start and s < window_end or (s == e and window_start <= s < window_end):
                events.append(Event(s, e, title, all_day, location, join, uid))

    events.sort(key=lambda ev: (ev.start, not ev.all_day))
    return events


def upcoming(events: List[Event], now: _dt.datetime, limit: int = 3,
             include_all_day: bool = False) -> List[Event]:
    """Events not yet over, soonest first (all-day events skipped by default)."""
    out = [e for e in events if e.end > now and (include_all_day or not e.all_day)]
    return out[:limit]


def countdown_text(ev: Event, now: _dt.datetime) -> str:
    if ev.start <= now < ev.end:
        return "now"
    mins = int((ev.start - now).total_seconds() // 60)
    if mins < 1:
        return "in <1m"
    if mins < 60:
        return f"in {mins}m"
    if ev.start.date() == now.date() and mins < 12 * 60:
        h, m = divmod(mins, 60)
        return f"in {h}h {m}m" if m else f"in {h}h"
    days = (ev.start.date() - now.date()).days
    clock = ev.start.strftime("%H:%M")
    if days == 0:
        return f"at {clock}"
    if days == 1:
        return f"tomorrow {clock}"
    return ev.start.strftime("%a ") + clock


def event_days(events: List[Event]) -> set:
    """Dates that have at least one event (multi-day events mark every day)."""
    days = set()
    for e in events:
        d = e.start.date()
        last = (e.end - _dt.timedelta(seconds=1)).date() if e.end > e.start else d
        while d <= last and len(days) < 2000:
            days.add(d)
            d += _dt.timedelta(days=1)
    return days


# ── config + fetch ───────────────────────────────────────────────────────────

def _config_path() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "calendar.json"


def load_ics_url() -> str:
    try:
        return str(json.loads(_config_path().read_text(encoding="utf-8")).get("ics_url", "")).strip()
    except (OSError, ValueError, AttributeError):
        return ""


def save_ics_url(url: str):
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ics_url": url.strip()}), encoding="utf-8")
    os.replace(tmp, path)


def normalize_url(url: str) -> str:
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[9:]
    return url


def fetch_ics(url: str, timeout: float = 15.0) -> str:
    url = normalize_url(url)
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("Calendar link must start with https://")
    req = urllib.request.Request(url, headers={"User-Agent": "PixelPet-Calendar/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(8 * 1024 * 1024)
    text = data.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text[:2000].upper():
        raise ValueError("That link didn't return an iCal calendar")
    return text
