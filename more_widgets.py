"""
More desktop widgets, in a macOS (frosted cards) or Linux (Conky-style
terminal) theme:

  • WeatherWidget     – city, big temperature, condition, feels-like / humidity / wind
  • CalendarWidget    – today plus the month grid
  • SystemWidget      – CPU / RAM / disk / network / uptime with CPU and RAM history
  • BatteryWidget     – charge ring, charging state and time left
  • WorldClockWidget  – four small analog clocks (day / night faces) for other cities
  • TodoWidget        – your PixelPet to-dos; click the circle to tick one off

Each widget only wakes up as often as its data changes (calendar once a
minute, system stats every 3 s while shown) and draws nothing in between.
"""

from __future__ import annotations

import calendar
import math
import time
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen

from desktop_widgets import WEATHER_GLYPHS, _battery, _DesktopWidget, _draw_text, _ease, _font

THEMES = {"macos": "macOS", "linux": "Linux (Conky)"}
MONO = "Consolas"

# key -> (title, default enabled)
EXTRA_WIDGETS: Dict[str, Tuple[str, bool]] = {
    "weather": ("Weather", True),
    "calendar": ("Calendar", True),
    "system": ("System Monitor", True),
    "battery": ("Battery", False),
    "worldclock": ("World Clock", False),
    "todos": ("Reminders", False),
}

DEFAULT_ZONES = [["Local", ""], ["London", "Europe/London"], ["New York", "America/New_York"], ["Tokyo", "Asia/Tokyo"]]

# Weather card colours (top, bottom) by condition, macOS-style.
SKY = {
    "sun": ("#4a90e2", "#2361b0"), "hot": ("#f39c35", "#d4561a"), "night": ("#1d2747", "#0a0f22"),
    "cloud": ("#6f8193", "#3e4b59"), "rain": ("#4f5f70", "#232d38"), "thunder": ("#3e3760", "#1a172b"),
    "snow": ("#8fb3d9", "#58799f"), "wind": ("#5f8fb0", "#33566f"),
}


# ── theme helpers ────────────────────────────────────────────────────────────

class Theme:
    def __init__(self, name: str, accent: QColor, k: float):
        self.name = name if name in THEMES else "macos"
        self.accent = accent
        self.k = k

    @property
    def linux(self) -> bool:
        return self.name == "linux"

    def font(self, px: float, weight: QFont.Weight = QFont.Weight.Normal, display: bool = False) -> QFont:
        if self.linux:
            return _font(px * self.k * 0.92, weight, MONO)
        return _font(px * self.k, weight, "Segoe UI Variable Display" if display else "Segoe UI")

    @property
    def text(self) -> QColor:
        return QColor(225, 235, 225) if self.linux else QColor(255, 255, 255, 240)

    @property
    def dim(self) -> QColor:
        return QColor(150, 165, 150) if self.linux else QColor(255, 255, 255, 150)

    def card(self, p: QPainter, r: QRectF, top: Optional[QColor] = None, bottom: Optional[QColor] = None):
        p.save()
        if self.linux:
            border = QColor(self.accent)
            border.setAlpha(120)
            p.setPen(QPen(border, 1.0))
            p.setBrush(QColor(6, 8, 10, 200))
            p.drawRoundedRect(r, 6 * self.k, 6 * self.k)
        else:
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0, top or QColor(40, 40, 50, 228))
            g.setColorAt(1, bottom or QColor(20, 20, 26, 228))
            p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
            p.setBrush(g)
            p.drawRoundedRect(r, 22 * self.k, 22 * self.k)
        p.restore()

    def heading(self, p: QPainter, r: QRectF, text: str, color: Optional[QColor] = None):
        if self.linux:
            text = f"── {text.lower()} " + "─" * 40
            f = self.font(11, QFont.Weight.Bold)
        else:
            text = text.upper()
            f = self.font(10.5, QFont.Weight.Bold)
        p.save()
        p.setClipRect(r)          # Linux headings run into a ruler line; just cut it at the edge
        _draw_text(p, r, text, f, color or self.accent,
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False, elide=not self.linux)
        p.restore()

    def bar(self, p: QPainter, r: QRectF, frac: float, color: Optional[QColor] = None):
        frac = max(0.0, min(1.0, frac))
        c = color or self.accent
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        if self.linux:
            cells = 24
            w = r.width() / cells
            on = int(round(frac * cells))
            for i in range(cells):
                cc = QColor(c) if i < on else QColor(255, 255, 255, 28)
                p.setBrush(cc)
                p.drawRect(QRectF(r.left() + i * w + 1, r.top(), w - 2, r.height()))
        else:
            rad = r.height() / 2
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(r, rad, rad)
            if frac > 0:
                p.setBrush(c)
                p.drawRoundedRect(QRectF(r.left(), r.top(), max(r.height(), r.width() * frac), r.height()), rad, rad)
        p.restore()


def _level_color(frac: float, accent: QColor) -> QColor:
    if frac >= 0.9:
        return QColor("#ff5b5b")
    if frac >= 0.75:
        return QColor("#ffb347")
    return accent


def _human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


# ── base ─────────────────────────────────────────────────────────────────────

class ExtraWidget(_DesktopWidget):
    BASE = (170, 170)
    SLOT = (0, 0)                 # default spot on the left side, in base units
    TICK_MS = 60_000              # how often the widget redraws itself

    def __init__(self, manager, key: str):
        self.KEY = key
        super().__init__(manager)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self.apply_size()

    @property
    def theme(self) -> Theme:
        return Theme(self._mgr.cfg.get("theme", "macos"), self._mgr.accent, self.scale)

    def apply_size(self):
        self.setFixedSize(int(self.BASE[0] * self.scale), int(self.BASE[1] * self.scale))
        self.update()

    def default_pos(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        k = self.scale
        return QPoint(int(g.left() + 40 + self.SLOT[0] * k), int(g.top() + 60 + self.SLOT[1] * k))

    def showEvent(self, e):
        super().showEvent(e)
        self.tick()
        self._timer.start(self.TICK_MS)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def tick(self):
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.paint_hit_area(p)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        self.draw(p, r, self.theme)
        p.end()

    def draw(self, p: QPainter, r: QRectF, t: Theme):
        raise NotImplementedError


# ── weather ──────────────────────────────────────────────────────────────────

class WeatherWidget(ExtraWidget):
    BASE = (170, 170)
    SLOT = (0, 0)
    TICK_MS = 120_000

    def draw(self, p, r, t):
        w = self._mgr.weather.info()
        icon = getattr(w, "icon_type", "cloud") if w else "cloud"
        if t.linux:
            t.card(p, r)
        else:
            top, bottom = SKY.get(icon, SKY["cloud"])
            t.card(p, r, QColor(top), QColor(bottom))
        k = t.k
        pad = 16 * k
        inner = r.adjusted(pad, pad * 0.9, -pad, -pad * 0.9)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if w is None:
            t.heading(p, QRectF(inner.left(), inner.top(), inner.width(), 18 * k), "Weather")
            _draw_text(p, inner.adjusted(0, 24 * k, 0, 0), "Waiting for weather…", t.font(13), t.dim,
                       left, shadow=False)
            return
        city = (w.city or "").split(",")[0].strip() or "Weather"
        if t.linux:
            t.heading(p, QRectF(inner.left(), inner.top(), inner.width(), 18 * k), "weather")
            _draw_text(p, QRectF(inner.left(), inner.top() + 24 * k, inner.width(), 18 * k), city,
                       t.font(13, QFont.Weight.Bold), t.text, left, shadow=False, elide=True)
            _draw_text(p, QRectF(inner.left(), inner.top() + 44 * k, inner.width(), 40 * k), f"{w.temp_c}°C",
                       t.font(34, QFont.Weight.Bold), t.accent, left, shadow=False)
            rows = [w.condition, f"feels {w.feels_like}°  hum {w.humidity}", f"wind {w.wind_speed}"]
            for i, row in enumerate(rows):
                _draw_text(p, QRectF(inner.left(), inner.top() + (90 + i * 17) * k, inner.width(), 16 * k), row,
                           t.font(11.5), t.dim if i else t.text, left, shadow=False, elide=True)
            return
        _draw_text(p, QRectF(inner.left(), inner.top(), inner.width(), 20 * k), city,
                   t.font(15, QFont.Weight.Bold), QColor(255, 255, 255), left, shadow=False, elide=True)
        _draw_text(p, QRectF(inner.left(), inner.top() + 18 * k, inner.width(), 54 * k), f"{w.temp_c}°",
                   t.font(46, QFont.Weight.Light, display=True), QColor(255, 255, 255), left, shadow=False)
        glyph = WEATHER_GLYPHS.get(icon, "☁")
        _draw_text(p, QRectF(inner.left(), inner.bottom() - 40 * k, 24 * k, 20 * k), glyph,
                   _font(16 * k, QFont.Weight.Normal, "Segoe UI Symbol"), QColor(255, 255, 255), left, shadow=False)
        _draw_text(p, QRectF(inner.left() + 24 * k, inner.bottom() - 40 * k, inner.width() - 24 * k, 20 * k),
                   w.condition, t.font(12.5, QFont.Weight.DemiBold), QColor(255, 255, 255), left, shadow=False,
                   elide=True)
        _draw_text(p, QRectF(inner.left(), inner.bottom() - 19 * k, inner.width(), 18 * k),
                   f"Feels {w.feels_like}°  ·  {w.humidity}", t.font(11.5), QColor(255, 255, 255, 200), left,
                   shadow=False, elide=True)


# ── calendar ─────────────────────────────────────────────────────────────────

class CalendarWidget(ExtraWidget):
    BASE = (356, 170)
    SLOT = (186, 0)

    def draw(self, p, r, t):
        t.card(p, r)
        k = t.k
        now = datetime.now()
        pad = 16 * k
        inner = r.adjusted(pad, pad * 0.9, -pad, -pad * 0.9)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        # left column: weekday and big date
        lw = 112 * k
        if t.linux:
            t.heading(p, QRectF(inner.left(), inner.top(), lw, 18 * k), "date")
            _draw_text(p, QRectF(inner.left(), inner.top() + 22 * k, lw, 18 * k), now.strftime("%A").lower(),
                       t.font(12.5, QFont.Weight.Bold), t.text, left, shadow=False)
            _draw_text(p, QRectF(inner.left(), inner.top() + 42 * k, lw, 64 * k), f"{now.day:02d}",
                       t.font(52, QFont.Weight.Bold), t.accent, left, shadow=False)
            _draw_text(p, QRectF(inner.left(), inner.top() + 108 * k, lw, 18 * k), now.strftime("%b %Y").lower(),
                       t.font(12), t.dim, left, shadow=False)
        else:
            _draw_text(p, QRectF(inner.left(), inner.top(), lw, 18 * k), now.strftime("%A").upper(),
                       t.font(11, QFont.Weight.Bold), t.accent, left, shadow=False)
            _draw_text(p, QRectF(inner.left(), inner.top() + 16 * k, lw, 70 * k), str(now.day),
                       t.font(58, QFont.Weight.Light, display=True), t.text, left, shadow=False)
            _draw_text(p, QRectF(inner.left(), inner.bottom() - 20 * k, lw, 18 * k), now.strftime("%B"),
                       t.font(13, QFont.Weight.DemiBold), t.dim, left, shadow=False)

        # right: month grid (Monday first)
        gx = inner.left() + lw + 8 * k
        gw = inner.right() - gx
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(now.year, now.month)
        rows = len(weeks) + 1
        cell_w = gw / 7.0
        cell_h = inner.height() / rows
        for i, name in enumerate("MTWTFSS"):
            _draw_text(p, QRectF(gx + i * cell_w, inner.top(), cell_w, cell_h), name,
                       t.font(10, QFont.Weight.Bold), t.accent if i >= 5 else t.dim, shadow=False)
        for wi, week in enumerate(weeks):
            for di, day in enumerate(week):
                if not day:
                    continue
                cell = QRectF(gx + di * cell_w, inner.top() + (wi + 1) * cell_h, cell_w, cell_h)
                today = day == now.day
                if today:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(t.accent)
                    rad = min(cell_w, cell_h) * 0.46
                    if t.linux:
                        p.drawRect(QRectF(cell.center().x() - rad, cell.center().y() - rad * 0.85, rad * 2, rad * 1.7))
                    else:
                        p.drawEllipse(cell.center(), rad, rad)
                color = QColor(10, 10, 14) if today else (t.dim if di >= 5 else t.text)
                _draw_text(p, cell, str(day), t.font(10.5, QFont.Weight.Bold if today else QFont.Weight.Normal),
                           color, shadow=False)


# ── system monitor ───────────────────────────────────────────────────────────

class SystemWidget(ExtraWidget):
    BASE = (300, 200)
    SLOT = (0, 186)
    TICK_MS = 3000
    HISTORY = 60

    def __init__(self, manager, key):
        self._ps = None
        self._cpu_hist: deque = deque(maxlen=self.HISTORY)
        self._ram_hist: deque = deque(maxlen=self.HISTORY)
        self._shown: Dict[str, float] = {}
        self._net = None
        self._stats: Dict[str, str] = {}
        super().__init__(manager, key)

    def _psutil(self):
        if self._ps is None:
            try:
                import psutil
                self._ps = psutil
                psutil.cpu_percent(None)          # prime the counter
            except Exception:
                self._ps = False
        return self._ps or None

    def tick(self):
        ps = self._psutil()
        if ps is None:
            self.update()
            return
        try:
            cpu = ps.cpu_percent(None)
            vm = ps.virtual_memory()
            disk = ps.disk_usage("C:\\")
            net = ps.net_io_counters()
            now = time.monotonic()
            down = up = 0.0
            if self._net is not None:
                dt = max(0.5, now - self._net[0])
                down = (net.bytes_recv - self._net[1]) / dt
                up = (net.bytes_sent - self._net[2]) / dt
            self._net = (now, net.bytes_recv, net.bytes_sent)
            up_s = int(time.time() - ps.boot_time())
            self._cpu_hist.append(cpu / 100.0)
            self._ram_hist.append(vm.percent / 100.0)
            self._shown = {"cpu": cpu / 100.0, "ram": vm.percent / 100.0, "disk": disk.percent / 100.0}
            self._stats = {
                "cpu": f"{cpu:.0f}%",
                "ram": f"{_human_bytes(vm.used)} / {_human_bytes(vm.total)}",
                "disk": f"{_human_bytes(disk.used)} / {_human_bytes(disk.total)}",
                "down": f"{_human_bytes(down)}/s",
                "up": f"{_human_bytes(up)}/s",
                "uptime": f"{up_s // 86400}d {up_s // 3600 % 24}h {up_s // 60 % 60}m" if up_s >= 86400
                else f"{up_s // 3600}h {up_s // 60 % 60}m",
            }
        except Exception:
            pass
        self.update()

    def _spark(self, p: QPainter, r: QRectF, hist, color: QColor, fill: bool):
        if len(hist) < 2:
            return
        path = QPainterPath()
        n = self.HISTORY - 1
        start = n - (len(hist) - 1)
        for i, v in enumerate(hist):
            x = r.left() + (start + i) / n * r.width()
            y = r.bottom() - v * r.height()
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        if fill:
            area = QPainterPath(path)
            area.lineTo(r.right(), r.bottom())
            area.lineTo(r.left() + start / n * r.width(), r.bottom())
            area.closeSubpath()
            fc = QColor(color)
            fc.setAlpha(50)
            p.fillPath(area, fc)
        p.setPen(QPen(color, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def draw(self, p, r, t):
        t.card(p, r)
        k = t.k
        pad = 16 * k
        inner = r.adjusted(pad, pad * 0.8, -pad, -pad * 0.8)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        t.heading(p, QRectF(inner.left(), inner.top(), inner.width() - 80 * k, 16 * k), "System")
        _draw_text(p, QRectF(inner.right() - 90 * k, inner.top(), 90 * k, 16 * k),
                   ("up " if t.linux else "Up ") + self._stats.get("uptime", "—"), t.font(10.5), t.dim, right,
                   shadow=False)
        if not self._stats:
            _draw_text(p, inner.adjusted(0, 24 * k, 0, 0), "Reading system stats…", t.font(12), t.dim, left,
                       shadow=False)
            return

        # CPU + RAM history graph
        graph = QRectF(inner.left(), inner.top() + 22 * k, inner.width(), 46 * k)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        for i in range(1, 4):
            y = graph.top() + graph.height() * i / 4
            p.drawLine(QPointF(graph.left(), y), QPointF(graph.right(), y))
        ram_c = QColor("#5ad1ff") if not t.linux else QColor("#d7c56a")
        self._spark(p, graph, self._ram_hist, ram_c, False)
        self._spark(p, graph, self._cpu_hist, t.accent, True)

        rows = [
            ("cpu", "CPU", self._stats["cpu"]),
            ("ram", "RAM", self._stats["ram"]),
            ("disk", "C:", self._stats["disk"]),
        ]
        y = graph.bottom() + 8 * k
        label_w = 40 * k
        for key, label, value in rows:
            frac = self._shown.get(key, 0.0)
            color = (ram_c if key == "ram" else _level_color(frac, t.accent)) if key != "cpu" else _level_color(frac, t.accent)
            _draw_text(p, QRectF(inner.left(), y, label_w, 16 * k), label.lower() if t.linux else label,
                       t.font(11, QFont.Weight.Bold), t.text, left, shadow=False)
            _draw_text(p, QRectF(inner.left() + label_w, y, inner.width() - label_w, 16 * k), value,
                       t.font(10.5), t.dim, right, shadow=False)
            t.bar(p, QRectF(inner.left() + label_w, y + 17 * k, inner.width() - label_w, 4 * k), frac, color)
            y += 26 * k
        net = f"↓ {self._stats['down']}   ↑ {self._stats['up']}"
        _draw_text(p, QRectF(inner.left(), y - 2 * k, inner.width(), 16 * k), net, t.font(10.5), t.dim, left,
                   shadow=False)


# ── battery ──────────────────────────────────────────────────────────────────

class BatteryWidget(ExtraWidget):
    BASE = (170, 170)
    SLOT = (316, 186)
    TICK_MS = 30_000

    def draw(self, p, r, t):
        t.card(p, r)
        k = t.k
        bat = _battery()
        pad = 16 * k
        inner = r.adjusted(pad, pad * 0.9, -pad, -pad * 0.9)
        t.heading(p, QRectF(inner.left(), inner.top(), inner.width(), 16 * k), "Battery")
        if bat is None:
            _draw_text(p, inner.adjusted(0, 20 * k, 0, 0), "No battery\n(plugged-in PC)", t.font(12), t.dim,
                       shadow=False)
            return
        pct, charging = bat
        frac = pct / 100.0
        color = QColor("#34c759") if charging else (QColor("#ff5b5b") if pct <= 20 else t.accent)
        c = QPointF(inner.center().x(), inner.top() + 22 * k + (inner.height() - 40 * k) / 2)
        rad = min(inner.width(), inner.height() - 40 * k) / 2 - 4 * k
        ring = QRectF(c.x() - rad, c.y() - rad, rad * 2, rad * 2)
        width = 9 * k
        cap = Qt.PenCapStyle.FlatCap if t.linux else Qt.PenCapStyle.RoundCap
        p.setPen(QPen(QColor(255, 255, 255, 30), width, Qt.PenStyle.SolidLine, cap))
        p.drawArc(ring, 0, 360 * 16)
        p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, cap))
        p.drawArc(ring, 90 * 16, int(-360 * 16 * frac))
        _draw_text(p, ring, f"{pct}%", t.font(24, QFont.Weight.Bold, display=True), t.text, shadow=False)
        state = "Charging ⚡" if charging and pct < 100 else ("Plugged in" if charging else self._time_left())
        _draw_text(p, QRectF(inner.left(), inner.bottom() - 16 * k, inner.width(), 16 * k), state,
                   t.font(11.5, QFont.Weight.DemiBold), color if charging else t.dim, shadow=False)

    @staticmethod
    def _time_left() -> str:
        try:
            import psutil
            b = psutil.sensors_battery()
            if b and b.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) and b.secsleft > 0:
                return f"{b.secsleft // 3600}h {b.secsleft // 60 % 60}m left"
        except Exception:
            pass
        return "On battery"


# ── world clock ──────────────────────────────────────────────────────────────

class WorldClockWidget(ExtraWidget):
    BASE = (356, 150)
    SLOT = (316, 402)

    def _zones(self) -> List[Tuple[str, Optional[datetime]]]:
        zones = self._mgr.cfg.get("worldclock", {}).get("zones") or DEFAULT_ZONES
        local = datetime.now().astimezone()
        out = []
        for label, tz in zones[:4]:
            try:
                if tz:
                    from zoneinfo import ZoneInfo
                    out.append((label, local.astimezone(ZoneInfo(tz))))
                else:
                    out.append((label, local))
            except Exception:
                out.append((label, None))
        return out

    def draw(self, p, r, t):
        t.card(p, r)
        k = t.k
        pad = 14 * k
        inner = r.adjusted(pad, pad, -pad, -pad)
        zones = self._zones()
        n = max(1, len(zones))
        col = inner.width() / n
        local = datetime.now().astimezone()
        for i, (label, dt) in enumerate(zones):
            cell = QRectF(inner.left() + i * col, inner.top(), col, inner.height())
            rad = min(col * 0.38, inner.height() * 0.3)
            c = QPointF(cell.center().x(), cell.top() + rad + 2 * k)
            if dt is None:
                continue
            day = 6 <= dt.hour < 18
            if t.linux:
                _draw_text(p, QRectF(cell.left(), cell.top(), col, rad * 2), dt.strftime("%H:%M"),
                           t.font(20, QFont.Weight.Bold), t.accent if day else t.text, shadow=False)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(245, 245, 247) if day else QColor(28, 28, 32))
                p.drawEllipse(c, rad, rad)
                hand_c = QColor(20, 20, 24) if day else QColor(240, 240, 245)
                for h in range(12):
                    a = math.radians(h * 30)
                    tick = QColor(hand_c)
                    tick.setAlpha(140)
                    p.setPen(QPen(tick, 1.2 * k))
                    p.drawLine(QPointF(c.x() + rad * 0.82 * math.sin(a), c.y() - rad * 0.82 * math.cos(a)),
                               QPointF(c.x() + rad * 0.92 * math.sin(a), c.y() - rad * 0.92 * math.cos(a)))
                mins = dt.minute
                hrs = dt.hour % 12 + mins / 60.0
                for ang, length, width, colr in ((hrs * 30, 0.5, 2.6, hand_c), (mins * 6, 0.75, 1.8, hand_c)):
                    a = math.radians(ang)
                    p.setPen(QPen(colr, width * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(c, QPointF(c.x() + rad * length * math.sin(a), c.y() - rad * length * math.cos(a)))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.accent)
                p.drawEllipse(c, 2.4 * k, 2.4 * k)
            _draw_text(p, QRectF(cell.left(), c.y() + rad + 6 * k, col, 16 * k),
                       label.lower() if t.linux else label, t.font(11.5, QFont.Weight.Bold), t.text, shadow=False,
                       elide=True)
            diff_h = (dt.utcoffset().total_seconds() - local.utcoffset().total_seconds()) / 3600.0
            when = "Today"
            if dt.date() > local.date():
                when = "Tomorrow"
            elif dt.date() < local.date():
                when = "Yesterday"
            off = "" if abs(diff_h) < 0.01 else (f"{diff_h:+.1f}h".replace(".0h", "h"))
            sub = f"{when}{', ' + off if off else ''}"
            _draw_text(p, QRectF(cell.left(), c.y() + rad + 22 * k, col, 14 * k), sub, t.font(9.5), t.dim,
                       shadow=False, elide=True)


# ── reminders (PixelPet to-dos) ──────────────────────────────────────────────

class TodoWidget(ExtraWidget):
    BASE = (300, 210)
    SLOT = (0, 402)
    TICK_MS = 20_000
    MAX_ROWS = 6

    def __init__(self, manager, key):
        self._rows: List[Tuple[QRectF, str]] = []
        self._done_anim: Dict[str, float] = {}
        super().__init__(manager, key)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._anim_frame)

    def _store(self):
        try:
            from todos import todo_store
            return todo_store()
        except Exception:
            return None

    def clicked(self, pos):
        for rect, item_id in self._rows:
            if rect.contains(pos):
                store = self._store()
                if store is not None:
                    store.toggle(item_id)
                    self._done_anim[item_id] = time.monotonic()
                    self._anim.start(33)
                return

    def _anim_frame(self):
        now = time.monotonic()
        self._done_anim = {k: v for k, v in self._done_anim.items() if now - v < 0.9}
        self.update()
        if not self._done_anim:
            self._anim.stop()

    def hideEvent(self, e):
        self._anim.stop()
        super().hideEvent(e)

    def draw(self, p, r, t):
        t.card(p, r)
        k = t.k
        pad = 16 * k
        inner = r.adjusted(pad, pad * 0.9, -pad, -pad * 0.9)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        store = self._store()
        items = store.items() if store is not None else []
        now = time.monotonic()
        # open items, plus ones ticked a moment ago (they fade out)
        shown = [i for i in items if not i.get("done") or i["id"] in self._done_anim][: self.MAX_ROWS]
        open_n = sum(1 for i in items if not i.get("done"))
        t.heading(p, QRectF(inner.left(), inner.top(), inner.width() - 40 * k, 16 * k), "Reminders")
        _draw_text(p, QRectF(inner.right() - 40 * k, inner.top() - 4 * k, 40 * k, 24 * k), str(open_n),
                   t.font(20, QFont.Weight.Bold, display=True), t.accent,
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        self._rows = []
        y = inner.top() + 26 * k
        row_h = 24 * k
        if not shown:
            _draw_text(p, QRectF(inner.left(), y, inner.width(), row_h * 2),
                       "All done ✓\nAdd to-dos from the Island or ask JARVIS", t.font(12), t.dim, left,
                       shadow=False)
            return
        for item in shown:
            row = QRectF(inner.left(), y, inner.width(), row_h)
            fade = 1.0
            if item["id"] in self._done_anim:
                fade = 1.0 - _ease((now - self._done_anim[item["id"]] - 0.35) / 0.55)
            p.save()
            p.setOpacity(max(0.0, fade))
            box = QRectF(row.left(), row.center().y() - 7 * k, 14 * k, 14 * k)
            done = bool(item.get("done"))
            p.setPen(QPen(t.accent, 1.6 * k))
            p.setBrush(t.accent if done else Qt.BrushStyle.NoBrush)
            if t.linux:
                p.drawRect(box)
            else:
                p.drawEllipse(box)
            text = item.get("text", "")
            f = t.font(12.5)
            f.setStrikeOut(done)
            _draw_text(p, QRectF(box.right() + 10 * k, row.top(), row.width() - 24 * k, row_h),
                       text, f, t.dim if done else t.text, left, shadow=False, elide=True)
            p.restore()
            self._rows.append((row, item["id"]))
            y += row_h
            if y + row_h > inner.bottom() + 2:
                break


WIDGET_CLASSES = {
    "weather": WeatherWidget,
    "calendar": CalendarWidget,
    "system": SystemWidget,
    "battery": BatteryWidget,
    "worldclock": WorldClockWidget,
    "todos": TodoWidget,
}
