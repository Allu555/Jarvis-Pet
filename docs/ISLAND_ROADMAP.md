# Origin Island — Feature Roadmap

Plan for 28 new Origin Island features. They are split into 6 phases, ordered so that shared foundations come first.

> **Before each feature:** `origin_island.py` (~12k lines) already has some of this, such as
> stopwatch, net speed, album-art colour, karaoke, shelf/drop, clipboard, screenshot, fullscreen, wheel events,
> `WindowsNotificationWatcher` and `AudioMeterService`. Search the code first. **Extend what exists; don't duplicate it.**

---

## Phase 0 — Foundations (do first)

These unblock almost every feature below.

| # | Task | Details |
|---|------|---------|
| F1 | **Activity framework** | A new `island_activities.py` with an `Activity` base class (`id`, `priority`, `compact_paint()`, `expanded_paint()`, `on_click()`, `expires_at`) and an `ActivityManager` that ranks live activities. This replaces the ad-hoc state checks in `_render_tick`. |
| F2 | **Split `origin_island.py`** | Move new features into mixins or modules (`island_widgets.py`, `island_media_plus.py`, `island_notify.py`, `island_hud.py`), the same way `island_today.py` and `island_jarvis.py` are done. Don't grow the 12k-line file. |
| F3 | **Background fetch helper** | One `QThreadPool` worker plus a TTL cache for every network widget (sports, stocks, prayer, delivery). No blocking on the UI thread. |
| F4 | **Settings schema** | Add an `island.widgets.*` section to `settings.json` and `settings.py`, with an on/off switch, a refresh interval and options for each feature. Add tray-menu toggles. |
| F5 | **Tests** | Add `tests/test_island_*.py` for the pure logic (parsers, countdown maths, ranking). Keep it working with CI. |

---

## Phase 1 — Quick wins (local, no external APIs)

| # | Feature | Implementation | Effort |
|---|---------|----------------|--------|
| 3 | **Multiple named timers** | Extend the existing stopwatch so it can hold a list of `TimerActivity` items, each with a label, duration and progress ring. Add input like "Tea 3m" in the command bar (#28). Sound and pet reaction when a timer ends. Keep timers across restarts. | S |
| 6 | **Exam/deadline countdown** | `deadlines.json`, plus anything from `ics_calendar.py` tagged `#deadline`. Colour goes green → amber (<3d) → red (<24h) → pulsing (<1h). | S |
| 7 | **Network monitor** | Reuse `_format_net_speed`. Add a ping thread (ICMP through `subprocess ping -n 1` or TCP connect to 1.1.1.1:443), a 60-point sparkline, and a "Wi-Fi dropped" alert built on `_win_get_internet_connected`. | S |
| 18 | **Mic/camera privacy dots** | Poll the registry key `HKCU\...\CapabilityAccessManager\ConsentStore\{microphone,webcam}\*`. When `LastUsedTimeStop == 0` the device is in use. Show an orange dot for the mic and a green dot for the camera; hover shows the app name. | S |
| 19 | **Volume/brightness/caps HUD** | Low-level keyboard hook for the volume keys and Caps/Num lock. Read the values with the existing `_win_get_system_volume` and brightness helpers. Animated bar in the pill. Option to hide the native Windows OSD; this needs testing. | M |
| 24 | **Auto-hide in fullscreen** | Extend the existing fullscreen check: compare the foreground window rect with the monitor rect, skipping the desktop and shell. Fade out, and show again on mouse-at-top. | S |

---

## Phase 2 — Media

| # | Feature | Implementation | Effort |
|---|---------|----------------|--------|
| 9 | **Music visualizer** | Bars and waveform from `AudioMeterService.get_peaks()` plus beat pulses from `beat.py`. 3 styles that plug into the existing `set_wave_style`. Cap it at 30 fps. | M |
| 10 | **Album-art glow** | Already partly there (`dominant`). Make the glow's ambient gradient use the dominant colour and a vibrant colour, with a smooth 400 ms crossfade when the track changes. | S |
| 11 | **Queue preview** | Windows' media API (GSMTC) has **no queue access**. Use the Spotify Web API (OAuth, `/me/player/queue`) where available and fall back to "Up next: unavailable". Hover card shows the next 3; clicking one skips to it. | L |
| 12 | **Karaoke mode** | Promote the existing karaoke and lyrics view to a large, centered, frameless overlay with the current line highlighted and the next line dimmed. Toggle with a double-click on the lyrics. | M |

---

## Phase 3 — Notifications and interaction

| # | Feature | Implementation | Effort |
|---|---------|----------------|--------|
| 13 | **Smart notification stack** | Extend `WindowsNotificationWatcher` (WinRT `UserNotificationListener`; needs notification access permission). Group by app, show a stack count and swipe to dismiss. **Quick reply:** WinRT can't reply to other apps' toasts, so open the app or use the clipboard with the reply text plus focus as a workaround. | L |
| 14 | **Incoming call card** | Detect Phone Link call toasts through #13, or HFP state through `bluetooth_service.py`. Accept/Decline sends the matching toast action, or media keys as a fallback. | L |
| 15 | **Drag-and-drop shelf** | Extend the existing shelf: actions to **send to phone** (`phone_drop_service.py`), **zip** (`zipfile`), **convert** (image formats through Pillow; PDF merge through `pypdf`) and **open with JARVIS**. | M |
| 16 | **Screenshot card** | Watch the clipboard for new images, plus `%USERPROFILE%\Pictures\Screenshots`. Show a thumbnail card with Copy / Annotate (simple pen-overlay widget) / Send to phone / Ask JARVIS (vision). | M |
| 17 | **Clipboard preview** | `QClipboard.dataChanged`, then a short preview. Actions: translate (JARVIS), web search, shorten URL (is.gd API), and a "history" list of the last 20 items. Skip anything that looks like a password (long strings with no spaces copied from password managers). | M |

---

## Phase 4 — Network widgets (external data)

All of these use the F3 fetch helper and are **off by default**.

| # | Feature | Data source | Effort |
|---|---------|-------------|--------|
| 1 | **Live sports scores** | Cricket: the Cricbuzz/CricAPI free tier. Football: football-data.org (free key). Pick favourite teams; the pill shows the score, and a wicket or goal triggers a pulse and a pet cheer. Poll every 30 s during a live match, otherwise every 10 min. | M |
| 2 | **Stock/crypto ticker** | Crypto: CoinGecko (no key). Stocks: Yahoo Finance or Alpha Vantage. Marquee in the collapsed pill; price-cross alerts saved in settings. | M |
| 4 | **Prayer/reminder times** | Aladhan API (`/timingsByCity`) with location from the weather setting. Countdown to the next time and an optional chime. Works offline after a daily fetch. | S |
| 5 | **Delivery/ride tracking** | There is no universal API. Parse ETA text from notifications (#13, e.g. "arriving in 12 min" from Swiggy, Zomato, Uber) or add one by hand ("Pizza 25m"). Shown as a Live Activity with a progress bar. | M |
| 8 | **Phone/earbuds battery** | Bluetooth battery through the `DEVPKEY_Bluetooth_Battery` property (WinRT/PnP query) in `bluetooth_service.py`. Phone battery through the Android app link. | M |

---

## Phase 5 — Visuals and feel

| # | Feature | Implementation | Effort |
|---|---------|----------------|--------|
| 20 | **Splitting Island** | With F1, when ≥2 activities are live, draw the main pill plus a separate small circle bubble, using a goo/metaball animation on split and merge. Clicking the bubble swaps priority. | L |
| 21 | **Pet lives on the Island** | `set_pet_anchor` exists. Add a "perch" mode where the pet sits on the pill's top edge, peeks over it when the Island expands, and jumps down to the desktop when clicked. Coordinate through `pet_manager.py`. | M |
| 22 | **Swipe/scroll gestures** | Extend `wheelEvent`: scroll changes the volume, Shift+scroll changes brightness. Mouse-drag or touchpad horizontal swipe skips to the next or previous track (velocity threshold). | S |
| 23 | **Themes/skins** | Glass (blur through `DwmSetWindowAttribute` acrylic), Neon (outer glow), Pixel (nearest-neighbour font and blocky corners), and Pet theme (colours taken from the current pet's sprite palette). Builds on `set_theme`. | M |
| 25 | **Second-monitor Island** | Create one `OriginIsland` instance per `QScreen` (setting: primary only / all / choose). Secondary islands show a chosen widget set. Handle screens being added or removed. | M |

---

## Phase 6 — JARVIS in the Island

| # | Feature | Implementation | Effort |
|---|---------|----------------|--------|
| 26 | **Live voice waveform** | Have JARVIS's audio module send mic RMS while listening and TTS RMS while speaking through `pet_bridge.py` or `island_jarvis.py`. Draw it with the visualizer renderer from #9, in blue while listening and in the accent colour while speaking. | M |
| 27 | **Inline answers** | Replies ≤ 140 characters go into an expanded card in the Island with typewriter text. Longer replies keep the JARVIS window and show a "Open full answer" chip. | S |
| 28 | **Quick command bar** | Double-click (or a hotkey such as Alt+Space) opens a text field in the Island. It supports app launch, file search, math, timers ("tea 3m"), and `>` to send the text to JARVIS. Fuzzy-match apps from the Start Menu `.lnk` files. | L |

---

## Suggested order and milestones

1. **M1 (Week 1):** F1–F5, then #3, #6, #7, #24
2. **M2 (Week 2):** #18, #19, #22, #10, #9, #12
3. **M3 (Week 3):** #15, #16, #17, #27, #28
4. **M4 (Week 4):** #13, #14, #5, #26
5. **M5 (Week 5):** #1, #2, #4, #8
6. **M6 (Week 6):** #20, #21, #23, #25, #11

## Risks and notes

- **Performance:** the README promises ~60 MB RAM and <1% CPU. Every widget must be lazy (no polling while it's disabled) and fetch in the background. Profile after each milestone.
- **Windows APIs:** notification access, the native OSD and the Bluetooth battery property differ across Win10 and Win11 builds. Test both.
- **Privacy:** clipboard, notifications, mic/camera and screenshots stay local. Nothing is sent online without an explicit action.
- **API keys:** keep them in `settings.json` (which git ignores) or env vars, never in commits.

---

## Status (2026-12-03)

All 28 features and F1–F5 are wired into the Island. 110 tests pass, and an offscreen smoke test runs every feature on the real `OriginIsland`.

| Feature | Where to find it |
|---|---|
| #9 Visualizer | Pet menu → Island → Music Visualizer, or Shift+click the wave button. Replaces the compact EQ and adds a strip in the music card. |
| #10 Album glow | Dominant + vibrant gradient behind the music card, 400 ms crossfade |
| #11 Spotify queue | Hover Next = up next 3; Ctrl+click Next = jump to one. Needs `island_widgets.spotify` tokens (or `SPOTIFY_*` env vars). |
| #1 Sports | `island_widgets.sports` with `cricapi_key` / `football_key` and `teams`. Polls every 30 s while live; a goal or wicket pulses the pill and the pet cheers. |
| #19 Native OSD | `island_widgets.volume_hud.hide_native_osd` (Win10 flyout only, best effort) |
| #20 Split Island | 2+ live activities → bubble with a metaball split. Click it to swap. |
| #21 Pet perch | Pet menu → Island → Pet Sits on the Island. Click the pet to hop down. |
| #23 Skins | Pet menu → Island → Island Skin (glass / neon / pixel / pet colours) |
| #25 Monitors | Pet menu → Island → Island on Monitors. Follows screens being plugged in or out. |
| #26 Voice waveform | JARVIS streams mic RMS through `pet_bridge` (`mic_rms`). TTS levels come from the system output meter. |

**Known limits:** Spotify, CricAPI and football-data need your own keys. Hiding the native OSD doesn't work on the Win11 flyout. The pixel skin changes the corners and border but not the fonts.
