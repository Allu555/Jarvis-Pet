"""
The "Today" tab of the Origin Island, plus the small things that go with it:

  • Focus      – 25 / 50 minute sessions; Do Not Disturb holds back cards while
                 one runs, a progress ring sits in the compact notch, and the
                 pets celebrate (via the island event bus) when it completes
  • Screen time – foreground app sampled every few seconds while you're active
  • To-do       – a short list shared with JARVIS (todos.py)
  • Calendar    – events from a private iCal link: next-event pill and day dots
                  in the Calendar tab, plus a heads-up card 5 minutes before
  • Pet status  – the primary pet's level and needs in the idle notch, sleepy
                  eyes when it's tired

Mixed into ``OriginIsland``; the island file only carries small hooks.
"""

from __future__ import annotations

import datetime as _dt
import math
import threading
import time
import webbrowser
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QInputDialog, QLineEdit

import ics_calendar
from focus_session import FocusSession
from island_events import island_bus
from screen_time import ScreenTimeTracker, foreground_app, format_duration
from todos import todo_store

STATE_TODAY = "today"
TODAY_SIZE = (420, 212)

FOCUS_COLOR = QColor(255, 159, 67)      # warm amber
BREAK_COLOR = QColor(48, 209, 88)        # Pomodoro break green
TODO_COLOR = QColor(52, 199, 89)        # done green
SCREEN_COLOR = QColor(100, 160, 255)    # screen-time blue

SAMPLE_MS = 5000                         # screen-time sampling period
ACTIVE_WINDOW = 120.0                    # no input for this long = away
CAL_REFRESH_MS = 15 * 60 * 1000
CAL_HEADS_UP = 5 * 60                    # seconds before an event
TODO_ROWS = 4

_RIGHT_X = 212.0                          # right column (to-do) left edge


class _CalendarLoader(QObject):
    loaded = Signal(object, str)          # (events | None, error)


class _TodoInput(QLineEdit):
    """Line edit that can take keyboard focus in the non-activating island window."""

    def mousePressEvent(self, e):
        self.window().activateWindow()
        self.setFocus()
        super().mousePressEvent(e)


class TodayMixin:

    # ── setup ────────────────────────────────────────────────────────────────

    def _init_today(self):
        self._focus = FocusSession()
        self._todos = todo_store()
        self._screen_time = ScreenTimeTracker()
        self._st_last = time.monotonic()
        self._st_last_save = time.monotonic()
        self._pet_status: Optional[Dict] = None

        self._st_timer = QTimer(self)
        self._st_timer.timeout.connect(self._today_sample)
        self._st_timer.start(SAMPLE_MS)

        self._focus_timer = QTimer(self)
        self._focus_timer.setInterval(1000)
        self._focus_timer.timeout.connect(self._focus_tick)

        self._todo_input = _TodoInput(self)
        self._todo_input.setPlaceholderText("Add a task…  (Enter)")
        self._todo_input.setMaxLength(140)
        self._todo_input.returnPressed.connect(self._todo_submit)
        self._todo_input.setStyleSheet("""
            QLineEdit {
                background-color: rgba(255, 255, 255, 14);
                border: 1px solid rgba(255, 255, 255, 30);
                border-radius: 8px;
                padding-left: 8px; padding-right: 8px;
                color: #ffffff;
                font-family: 'Segoe UI'; font-size: 11px;
                selection-background-color: rgba(52, 199, 89, 120);
            }
            QLineEdit:focus { border: 1px solid rgba(52, 199, 89, 200); background-color: rgba(255, 255, 255, 20); }
        """)
        self._todo_input.hide()

        # Calendar (iCal link kept in APPDATA, never in settings.json)
        self._cal_events: List[ics_calendar.Event] = []
        self._cal_days: set = set()
        self._cal_error = ""
        self._cal_loading = False
        self._cal_loaded_once = False
        self._cal_notified: set = set()
        self._cal_loader = _CalendarLoader()
        self._cal_loader.loaded.connect(self._cal_on_loaded)
        self._cal_timer = QTimer(self)
        self._cal_timer.timeout.connect(self._cal_refresh)
        self._cal_timer.start(CAL_REFRESH_MS)
        self._cal_tick = QTimer(self)
        self._cal_tick.timeout.connect(self._cal_check_soon)
        self._cal_tick.start(30 * 1000)
        QTimer.singleShot(4000, self._cal_refresh)

        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._screen_time.save)

    # ── geometry of the today card (content coordinates) ────────────────────

    def _today_layout(self, w: int) -> Dict[str, QRectF]:
        right_w = w - 16.0 - _RIGHT_X
        return {
            "focus": QRectF(16, 36, 188, 82),
            "screen": QRectF(16, 124, 188, 82),
            "todo": QRectF(_RIGHT_X, 36, right_w, 170),
            "focus_btn_a": QRectF(86, 86, 34, 22),
            "focus_btn_c": QRectF(124, 86, 34, 22),
            "focus_btn_b": QRectF(162, 86, 34, 22),
            "todo_clear": QRectF(w - 16 - 66, 40, 58, 18),
            "todo_input": QRectF(_RIGHT_X + 8, 176, right_w - 16, 24),
        }

    def _today_rows(self, w: int) -> List[Tuple[Dict, QRectF]]:
        items = self._todos.items()[:TODO_ROWS]
        return [(it, QRectF(_RIGHT_X + 6, 62 + i * 27, w - 16 - _RIGHT_X - 12, 25))
                for i, it in enumerate(items)]

    # ── keep the to-do input in place / visible only on the Today card ──────

    def _today_update_widgets(self):
        show = (self._state == STATE_TODAY and self._morph_progress > 0.85
                and not getattr(self, "_is_morphing", False))
        if show:
            r = self._today_layout(self._content_w())["todo_input"]
            self._todo_input.setGeometry(int(r.x() + self._content_inset()), int(r.y()),
                                         int(r.width()), int(r.height()))
            if self._todo_input.isHidden():
                self._todo_input.show()
        elif not self._todo_input.isHidden():
            self._todo_input.hide()
            self._todo_input.clearFocus()

    # ── focus ────────────────────────────────────────────────────────────────

    def focus_start(self, minutes: float):
        self._focus.start(minutes)
        self._focus_timer.start()
        island_bus().emit("focus_start", f"{int(minutes)} minute focus")
        self._ambient_toast_time = time.monotonic()
        self._ambient_toast_name = f"Focus {int(minutes)}m · Do Not Disturb on 🌙"
        self._wake_timer()
        self.update()

    def focus_pomodoro(self):
        """25 min focus, 5 min break, ×4, then a 15 min break."""
        self._focus.start_pomodoro()
        self._focus_timer.start()
        plan = self._focus.plan
        island_bus().emit("focus_start", f"{int(plan['work'])} minute focus")
        self._ambient_toast_time = time.monotonic()
        self._ambient_toast_name = f"🍅 Pomodoro · round 1 of {plan['rounds']} · DND on"
        self._wake_timer()
        self.update()

    def focus_skip(self):
        """Pomodoro: jump to the next phase (end a break early, or take it now)."""
        if self._focus.pomodoro and self._focus.active:
            was = self._focus.phase
            self._focus.skip()
            self._focus_phase_changed(was, announce=False)

    def focus_color(self) -> QColor:
        return BREAK_COLOR if self._focus.in_break else FOCUS_COLOR

    def focus_stop(self):
        mins = self._focus.stop()
        self._focus_timer.stop()
        island_bus().emit("focus_end", f"{mins} minutes")
        self._ambient_toast_time = time.monotonic()
        self._ambient_toast_name = "Focus stopped · notifications back on"
        self._wake_timer()
        self.update()

    def _focus_dnd(self) -> bool:
        return self._focus.quiet

    def _focus_tick(self):
        f = self._focus
        if f.poll():
            was, held, mins = f.phase, f.suppressed, int(round(f.duration / 60))
            f.advance()
            if was == "focus":
                island_bus().emit("focus_done", f"{mins} minutes")     # the pets cheer
                if f.in_break:
                    title = "Break time ☕"
                    body = (f"{mins} minutes done — round {f.round} of {f.plan['rounds']}. "
                            f"Rest for {int(round(f.duration / 60))} minutes.")
                else:
                    title = "Focus session complete 🎉"
                    body = f"{mins} minutes done. "
                if held:
                    body += f" {held} notification{'s' if held != 1 else ''} were held back."
                elif not f.in_break:
                    body += "Nice work!"
                self.show_notification("Focus", title, body.strip(), force=True)
            self._focus_phase_changed(was)
        self.update()

    def _focus_phase_changed(self, was: str, announce: bool = True):
        """After a Pomodoro phase ends (or is skipped): start-of-phase bus events and cards."""
        f = self._focus
        if not f.active:
            self._focus_timer.stop()
            if was == "break":
                self.show_notification("Focus", "Pomodoro set complete 🍅",
                                       f"{f.plan['rounds']} rounds done today. Great work!", force=True)
                island_bus().emit("focus_end", "pomodoro")
        elif f.phase == "focus" and was == "break":
            island_bus().emit("focus_start", f"{int(round(f.duration / 60))} minute focus")
            self.show_notification("Focus", f"Back to focus · round {f.round} of {f.plan['rounds']} 🎯",
                                   "Break's over. Do Not Disturb is on again.", force=True)
        elif f.in_break and was == "focus" and not announce:
            island_bus().emit("focus_end", "break")
        self._wake_timer()
        self.update()

    # ── screen time ──────────────────────────────────────────────────────────

    def _today_sample(self):
        now = time.monotonic()
        elapsed, self._st_last = now - self._st_last, now
        try:
            from reactions import seconds_since_last_input
            idle = seconds_since_last_input()
        except Exception:
            idle = 0.0
        if idle < ACTIVE_WINDOW:
            self._screen_time.record(foreground_app(), elapsed)
        if now - self._st_last_save > 60:
            self._st_last_save = now
            self._screen_time.save()
        if self._state == STATE_TODAY:
            self.update()

    # ── to-do ────────────────────────────────────────────────────────────────

    def _todo_submit(self):
        text = self._todo_input.text().strip()
        if text:
            self._todos.add(text)
            self._todo_input.clear()
            self.update()

    # ── pet status (pushed by the primary pet) ──────────────────────────────

    def set_pet_status(self, name: str, level: int, fullness: float, energy: float,
                       happiness: float, sleeping: bool = False):
        self._pet_status = {"name": name, "level": int(level), "fullness": float(fullness),
                            "energy": float(energy), "happiness": float(happiness),
                            "sleeping": bool(sleeping)}

    def _pet_is_sleepy(self) -> bool:
        st = self._pet_status
        return bool(st and (st["sleeping"] or st["energy"] < 20))

    # ── calendar ─────────────────────────────────────────────────────────────

    def _cal_refresh(self):
        url = ics_calendar.load_ics_url()
        if not url or self._cal_loading:
            return
        self._cal_loading = True

        def work():
            try:
                text = ics_calendar.fetch_ics(url)
                now = _dt.datetime.now()
                start = (now - _dt.timedelta(days=40)).replace(hour=0, minute=0, second=0, microsecond=0)
                evs = ics_calendar.parse_ics(text, start, now + _dt.timedelta(days=60))
                self._cal_loader.loaded.emit(evs, "")
            except Exception as e:                     # network / bad link
                self._cal_loader.loaded.emit(None, str(e)[:80] or type(e).__name__)

        threading.Thread(target=work, name="ics-fetch", daemon=True).start()

    def _cal_on_loaded(self, events, error: str):
        self._cal_loading = False
        if events is None:
            self._cal_error = error
        else:
            self._cal_error = ""
            self._cal_events = events
            self._cal_days = ics_calendar.event_days(events)
            self._cal_loaded_once = True
            self._cal_check_soon()
        self.update()

    def _cal_next(self) -> Optional[ics_calendar.Event]:
        nxt = ics_calendar.upcoming(self._cal_events, _dt.datetime.now(), limit=1)
        return nxt[0] if nxt else None

    def _cal_check_soon(self):
        now = _dt.datetime.now()
        for ev in ics_calendar.upcoming(self._cal_events, now, limit=3):
            secs = (ev.start - now).total_seconds()
            key = (ev.uid, ev.start)
            if 0 <= secs <= CAL_HEADS_UP and key not in self._cal_notified:
                self._cal_notified.add(key)
                body = f"Starts {ics_calendar.countdown_text(ev, now)}"
                if ev.join_url:
                    body += " · click to join"
                elif ev.location:
                    body += f" · {ev.location[:40]}"
                self.show_notification("Calendar", ev.title, body, url=ev.join_url)
                island_bus().emit("calendar_soon", ev.title)

    def _cal_pill_clicked(self):
        """Calendar tab pill: join / connect a calendar."""
        ev = self._cal_next()
        if ev and ev.join_url and (ev.start - _dt.datetime.now()).total_seconds() < 15 * 60:
            webbrowser.open(ev.join_url)
            return
        if not ics_calendar.load_ics_url() or self._cal_error:
            self._cal_connect_dialog()
        else:
            self._cal_refresh()

    def _cal_connect_dialog(self):
        current = ics_calendar.load_ics_url()
        text, ok = QInputDialog.getText(
            self, "Connect a calendar",
            "Paste your calendar's private iCal (.ics) link.\n"
            "Google Calendar: Settings → your calendar → 'Secret address in iCal format'.\n"
            "Outlook: Settings → Calendar → Shared calendars → Publish → ICS link.\n"
            "Leave empty to disconnect.",
            QLineEdit.EchoMode.Normal, current)
        if not ok:
            return
        url = ics_calendar.normalize_url(text)
        ics_calendar.save_ics_url(url)
        self._cal_events, self._cal_days, self._cal_error = [], set(), ""
        self._cal_loaded_once = False
        if url:
            self._cal_refresh()
        self.update()

    def _cal_pill_text(self) -> Tuple[str, Optional[QColor]]:
        """Text for the Calendar tab's status pill (None colour = default)."""
        if not ics_calendar.load_ics_url():
            return "＋ Connect calendar", None
        if self._cal_error and not self._cal_loaded_once:
            return "⚠ Link failed · fix", QColor(255, 120, 120)
        if not self._cal_loaded_once:
            return "Loading…", None
        ev = self._cal_next()
        if ev is None:
            return "⚡ All Clear", None
        now = _dt.datetime.now()
        soon = (ev.start - now).total_seconds() < 60 * 60     # within the hour (or ongoing)
        return f"{ics_calendar.countdown_text(ev, now)} · {ev.title}", (FOCUS_COLOR if soon else None)

    # ── hit testing / clicks ─────────────────────────────────────────────────

    def _today_button_at(self, pos: QPoint, w: int) -> Optional[str]:
        pt = QPointF(pos)
        L = self._today_layout(w)
        f = self._focus
        if L["focus_btn_a"].adjusted(-2, -2, 2, 2).contains(pt):
            return "focus_more" if f.active else "focus_25"
        if L["focus_btn_c"].adjusted(-2, -2, 2, 2).contains(pt):
            if not f.active:
                return "focus_50"
            return "focus_skip" if f.pomodoro else None
        if L["focus_btn_b"].adjusted(-2, -2, 2, 2).contains(pt):
            return "focus_stop" if f.active else "focus_pomo"
        if any(i.get("done") for i in self._todos.items()) and L["todo_clear"].contains(pt):
            return "todo_clear"
        for it, r in self._today_rows(w):
            if r.contains(pt):
                if pt.x() >= r.right() - 22:
                    return f"todo_del_{it['id']}"
                return f"todo_toggle_{it['id']}"
        return None

    def _today_handle_click(self, pos: QPoint) -> bool:
        btn = self._today_button_at(pos, self._content_w())
        if not btn:
            return False
        if btn == "focus_25":
            self.focus_start(25)
        elif btn == "focus_50":
            self.focus_start(50)
        elif btn == "focus_pomo":
            self.focus_pomodoro()
        elif btn == "focus_skip":
            self.focus_skip()
        elif btn == "focus_more":
            self._focus.extend(5)
        elif btn == "focus_stop":
            self.focus_stop()
        elif btn == "todo_clear":
            self._todos.clear_done()
        elif btn.startswith("todo_del_"):
            self._todos.remove(btn[len("todo_del_"):])
        elif btn.startswith("todo_toggle_"):
            it = self._todos.toggle(btn[len("todo_toggle_"):])
            if it and it.get("done"):
                island_bus().emit("todo_done", it["text"])
        self.update()
        return True

    # ── painting: Today card ─────────────────────────────────────────────────

    def _paint_today(self, p: QPainter, theme: dict, w: int, h: int):
        bg_path = self._content_body_path(w, h, self._corner_radius, self._is_flush_notch())
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillPath(bg_path, self._get_background_color())
        p.restore()
        self._paint_tab_headers(p, theme, w, active_tab=STATE_TODAY)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        L = self._today_layout(w)
        for key in ("focus", "screen", "todo"):
            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.setBrush(QColor(255, 255, 255, 10))
            p.drawRoundedRect(L[key], 12, 12)
        self._paint_today_focus(p, theme, L)
        self._paint_today_screen(p, theme, L["screen"])
        self._paint_today_todos(p, theme, w, L)
        p.restore()

    def _today_button(self, p: QPainter, r: QRectF, key: str, label: str, color: QColor, filled: bool):
        hov = self._btn_hover_anim.get(key, 0.0)
        prs = self._btn_press_anim.get(key, 0.0)
        p.save()
        sc = (1.0 + 0.04 * hov) * (1.0 - 0.08 * prs)
        p.translate(r.center())
        p.scale(sc, sc)
        p.translate(-r.center())
        if filled:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color.red(), color.green(), color.blue(), int(200 + 55 * hov)))
            txt = QColor(20, 14, 6)
        else:
            p.setPen(QPen(QColor(255, 255, 255, int(30 + 50 * hov)), 1.0))
            p.setBrush(QColor(255, 255, 255, int(16 + 22 * hov)))
            txt = QColor(255, 255, 255, 230)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.Bold))
        p.setPen(txt)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
        p.restore()

    def _paint_today_focus(self, p: QPainter, theme: dict, L: Dict[str, QRectF]):
        f = self._focus
        color = self.focus_color()
        cx, cy, rad = 50.0, 77.0, 24.0
        # track + progress ring
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 28), 4.0))
        p.drawEllipse(QPointF(cx, cy), rad, rad)
        if f.active:
            span = -int(360 * 16 * max(0.002, 1.0 - f.progress()))
            pen = QPen(color, 4.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), 90 * 16, span)
            if f.pomodoro:      # one dot per round under the ring
                n = f.plan["rounds"]
                for i in range(n):
                    done = i < f.round - 1 or (i == f.round - 1 and f.in_break)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(color if done else QColor(255, 255, 255, 45))
                    p.drawEllipse(QPointF(cx + (i - (n - 1) / 2.0) * 7.0, cy + rad + 7.5), 2.1, 2.1)
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.setFont(QFont("Segoe UI", 8.5, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255))
            p.drawText(QRectF(cx - rad, cy - 9, rad * 2, 18), Qt.AlignmentFlag.AlignCenter, f.remaining_text())
        else:
            # idle: small target glyph with a slow breathing glow
            br = 0.5 + 0.5 * math.sin(time.monotonic() * 1.6)
            p.setPen(QPen(QColor(FOCUS_COLOR.red(), FOCUS_COLOR.green(), FOCUS_COLOR.blue(), int(150 + 60 * br)), 1.6))
            p.drawEllipse(QPointF(cx, cy), 9.0, 9.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(FOCUS_COLOR)
            p.drawEllipse(QPointF(cx, cy), 3.2, 3.2)

        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(86, 44, 112, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   ("Break ☕" if f.in_break else "Focusing") if f.active else "Focus")
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(theme["text_secondary"])
        if f.in_break:
            sub = f"Round {f.round} of {f.plan['rounds']} done · rest"
        elif f.active:
            sub = "Do Not Disturb on"
            if f.pomodoro:
                sub = f"Round {f.round}/{f.plan['rounds']} · DND on"
            if f.suppressed:
                sub += f" · {f.suppressed} held"
        else:
            sub = f.stats_text()
        fm = p.fontMetrics()
        p.drawText(QRectF(86, 60, 112, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(sub, Qt.TextElideMode.ElideRight, 112))
        if f.active:
            self._today_button(p, L["focus_btn_a"], "focus_more", "+5m", color, False)
            if f.pomodoro:
                self._today_button(p, L["focus_btn_c"], "focus_skip", "Skip", color, False)
            self._today_button(p, L["focus_btn_b"], "focus_stop", "Stop", color, False)
        else:
            self._today_button(p, L["focus_btn_a"], "focus_25", "25m", FOCUS_COLOR, True)
            self._today_button(p, L["focus_btn_c"], "focus_50", "50m", FOCUS_COLOR, False)
            self._today_button(p, L["focus_btn_b"], "focus_pomo", "🍅", FOCUS_COLOR, False)

    def _paint_today_screen(self, p: QPainter, theme: dict, r: QRectF):
        total = self._screen_time.total_today()
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(r.x() + 10, r.y() + 6, 100, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Screen time")
        p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.DemiBold))
        p.setPen(SCREEN_COLOR)
        p.drawText(QRectF(r.right() - 90, r.y() + 6, 80, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   format_duration(total) if total >= 60 else "")
        top = self._screen_time.top_today(3)
        if not top:
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(theme["text_secondary"])
            p.drawText(r.adjusted(10, 22, -10, -6), Qt.AlignmentFlag.AlignCenter, "Counting the apps you use today")
            return
        peak = max(s for _, s in top) or 1.0
        fm_font = QFont("Segoe UI", 7)
        p.setFont(fm_font)
        fm = p.fontMetrics()
        for i, (app, secs) in enumerate(top):
            y = r.y() + 26 + i * 17
            p.setPen(QColor(255, 255, 255, 215))
            p.drawText(QRectF(r.x() + 10, y, 62, 14), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(app, Qt.TextElideMode.ElideRight, 62))
            bar = QRectF(r.x() + 76, y + 4, 66, 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 20))
            p.drawRoundedRect(bar, 3, 3)
            fill = QRectF(bar.x(), bar.y(), max(4.0, bar.width() * secs / peak), bar.height())
            a = 230 - i * 50
            p.setBrush(QColor(SCREEN_COLOR.red(), SCREEN_COLOR.green(), SCREEN_COLOR.blue(), a))
            p.drawRoundedRect(fill, 3, 3)
            p.setPen(theme["text_secondary"])
            p.drawText(QRectF(r.right() - 44, y, 36, 14), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       format_duration(secs))

    def _paint_today_todos(self, p: QPainter, theme: dict, w: int, L: Dict[str, QRectF]):
        r = L["todo"]
        items = self._todos.items()
        open_n = sum(1 for i in items if not i.get("done"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(r.x() + 10, r.y() + 4, 60, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "To-do")
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(theme["text_secondary"])
        p.drawText(QRectF(r.x() + 52, r.y() + 4, 60, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   f"{open_n} left" if items else "")
        if any(i.get("done") for i in items):
            cr = L["todo_clear"]
            hov = self._btn_hover_anim.get("todo_clear", 0.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(10 + 24 * hov)))
            p.drawRoundedRect(cr, 9, 9)
            p.setPen(QColor(255, 255, 255, int(150 + 90 * hov)))
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, "Clear done")

        rows = self._today_rows(w)
        if not rows:
            p.setPen(theme["text_secondary"])
            p.setFont(QFont("Segoe UI", 7.5))
            p.drawText(QRectF(r.x() + 10, r.y() + 34, r.width() - 20, 90), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       "Nothing on the list.\nType below, or ask JARVIS:\n“add call mum to my to-do list”")
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        for it, rr in rows:
            tid = it["id"]
            hov = self._btn_hover_anim.get(f"todo_toggle_{tid}", 0.0)
            dhov = self._btn_hover_anim.get(f"todo_del_{tid}", 0.0)
            row_hov = max(hov, dhov)
            if row_hov > 0.01:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, int(14 * row_hov)))
                p.drawRoundedRect(rr, 7, 7)
            done = bool(it.get("done"))
            ccx, ccy = rr.x() + 13, rr.center().y()
            if done:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(TODO_COLOR)
                p.drawEllipse(QPointF(ccx, ccy), 6.5, 6.5)
                pen = QPen(QColor(10, 30, 14), 1.6)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(ccx - 3, ccy), QPointF(ccx - 0.8, ccy + 2.4))
                p.drawLine(QPointF(ccx - 0.8, ccy + 2.4), QPointF(ccx + 3.2, ccy - 2.4))
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(255, 255, 255, int(110 + 100 * hov)), 1.4))
                p.drawEllipse(QPointF(ccx, ccy), 6.0, 6.0)
            txt_rect = QRectF(rr.x() + 26, rr.y(), rr.width() - 50, rr.height())
            p.setPen(QColor(255, 255, 255, 110) if done else QColor(255, 255, 255, 235))
            f = QFont("Segoe UI", 8)
            f.setStrikeOut(done)
            p.setFont(f)
            p.drawText(txt_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(it["text"], Qt.TextElideMode.ElideRight, int(txt_rect.width())))
            if row_hov > 0.01:          # delete ✕ only while the row is hovered
                xc, yc = rr.right() - 11, ccy
                p.setPen(QPen(QColor(255, 120, 120, int(row_hov * (150 + 100 * dhov))), 1.4,
                              Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(xc - 3, yc - 3), QPointF(xc + 3, yc + 3))
                p.drawLine(QPointF(xc + 3, yc - 3), QPointF(xc - 3, yc + 3))
        extra = len(items) - len(rows)
        if extra > 0:
            p.setFont(QFont("Segoe UI", 6.5))
            p.setPen(theme["text_secondary"])
            p.drawText(QRectF(r.x() + 10, 62 + TODO_ROWS * 27 - 3, r.width() - 20, 12),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"+{extra} more")

    # ── painting: compact notch extras ───────────────────────────────────────

    def _paint_today_compact_overlay(self, p: QPainter, theme: dict, w: int, h: int):
        """Focus countdown or pet status on the flanks of the idle notch."""
        if h > 60:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = h / 2.0 + 1
        if self._focus.active:
            # left: time left · right: progress ring
            color = self.focus_color()
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.setPen(color)
            p.drawText(QRectF(18, cy - 8, 60, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       ("☕ " if self._focus.in_break else "") + self._focus.remaining_text())
            rx, rad = w - 30.0, 7.0
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 40), 2.2))
            p.drawEllipse(QPointF(rx, cy), rad, rad)
            pen = QPen(color, 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(rx - rad, cy - rad, rad * 2, rad * 2), 90 * 16,
                      -int(360 * 16 * max(0.002, 1.0 - self._focus.progress())))
        p.restore()

    # ── tab icon ─────────────────────────────────────────────────────────────

    def _draw_vector_today_icon(self, p: QPainter, cx: float, cy: float, color: QColor):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), 6.0, 6.0)
        path = QPainterPath()
        path.moveTo(cx - 2.8, cy + 0.2)
        path.lineTo(cx - 0.6, cy + 2.4)
        path.lineTo(cx + 3.0, cy - 2.2)
        p.drawPath(path)
        p.restore()
