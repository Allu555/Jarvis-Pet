"""
Phase 5 & Media Queue Visuals for Origin Island (M6):
  • #20 Splitting Island (main pill + detached bubble geometry + priority swap)
  • #21 Pet lives on the Island (perch on pill top edge + hop down on click)
  • #23 Themes / skins (glass acrylic, neon glow, pixel blocky, pet palette)
  • #25 Second-monitor Island (per-QScreen manager: primary / all / choose)
  • #11 Spotify Queue preview (OAuth /me/player/queue + graceful fallback)
"""

from __future__ import annotations

import ctypes
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import math
import time
import urllib.parse

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QApplication, QMenu, QWidget


# ── #20 Splitting Island Geometry ────────────────────────────────────────────

@dataclass
class SplitLayout:
    main_rect: QRectF
    bubble_rect: Optional[QRectF]
    bridge_strength: float  # 0.0 (separated) .. 1.0 (merged)


def compute_split_layout(
    origin_x: float,
    origin_y: float,
    pill_w: float,
    pill_h: float,
    activity_count: int,
    split_progress: float = 1.0,
) -> SplitLayout:
    """When >= 2 live activities exist, detach a secondary circle bubble on the right."""
    main = QRectF(origin_x, origin_y, pill_w, pill_h)
    if activity_count < 2 or split_progress <= 0.01:
        return SplitLayout(main_rect=main, bubble_rect=None, bridge_strength=1.0)
    gap = 8.0 * split_progress
    bubble_d = pill_h
    bx = origin_x + pill_w + gap
    bubble = QRectF(bx, origin_y, bubble_d, bubble_d)
    return SplitLayout(main_rect=main, bubble_rect=bubble, bridge_strength=max(0.0, 1.0 - split_progress))


# ── #21 Pet Lives on the Island ──────────────────────────────────────────────

class IslandPerchCoordinator:
    """Computes perch anchor on top edge of Origin Island and toggles perch state."""

    def __init__(self) -> None:
        self.perched_pet_id: Optional[str] = None

    def anchor_point(self, island_x: float, island_y: float, island_w: float, pet_size: int) -> Tuple[float, float]:
        px = island_x + (island_w - pet_size) / 2.0
        py = max(0.0, island_y - pet_size * 0.65)
        return px, py

    def toggle_perch(self, pet_id: str) -> bool:
        if self.perched_pet_id == pet_id:
            self.perched_pet_id = None
            return False
        self.perched_pet_id = pet_id
        return True


# ── #23 Themes / Skins & Pet Sprite Palette ──────────────────────────────────

SKIN_PRESETS: Dict[str, Dict[str, object]] = {
    "glass": {"corner_radius": 20.0, "blur": True, "glow": False, "font_family": "Segoe UI"},
    "neon": {"corner_radius": 20.0, "blur": False, "glow": True, "font_family": "Segoe UI"},
    "pixel": {"corner_radius": 4.0, "blur": False, "glow": False, "font_family": "Consolas"},
    "pet": {"corner_radius": 20.0, "blur": False, "glow": True, "font_family": "Segoe UI"},
}


def extract_sprite_accent(sprite_path: Path) -> QColor:
    """Sample dominant vibrant color from a pet sprite PNG."""
    try:
        with Image.open(sprite_path) as im:
            small = im.convert("RGBA").resize((32, 32))
            best_score = -1.0
            best_rgb = (130, 190, 255)
            for r, g, b, a in small.getdata():
                if a < 128:
                    continue
                mx, mn = max(r, g, b), min(r, g, b)
                sat = (mx - mn) / max(1, mx)
                score = sat * (mx / 255.0)
                if score > best_score:
                    best_score = score
                    best_rgb = (r, g, b)
            return QColor(*best_rgb)
    except Exception:
        return QColor(130, 190, 255)


def apply_windows_acrylic(hwnd: int, enable: bool = True) -> bool:
    """Enable Windows 11/10 DWM dark acrylic backdrop on HWND (best-effort)."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        dwm = ctypes.WinDLL("dwmapi")
        val = ctypes.c_int(3 if enable else 1)  # DWMSBT_TRANSIENTWINDOW = 3
        res = dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(38), ctypes.byref(val), ctypes.sizeof(val))
        return res == 0
    except Exception:
        return False


# ── #25 Second-Monitor Island Manager ────────────────────────────────────────

class MultiMonitorIslandManager:
    """Tracks secondary screen Island windows when monitor_mode is 'all' or 'choose'."""

    def __init__(self) -> None:
        self.secondary_islands: Dict[str, object] = {}

    def target_screens(self, mode: str = "primary", chosen_names: Optional[List[str]] = None) -> list:
        screens = QGuiApplication.screens()
        if not screens or mode == "primary":
            return []
        primary = QGuiApplication.primaryScreen()
        others = [s for s in screens if s is not primary]
        if mode == "choose" and chosen_names:
            wanted = set(chosen_names)
            return [s for s in others if s.name() in wanted]
        return others


# ── #11 Spotify Queue Preview ────────────────────────────────────────────────

class SpotifyQueueService:
    """Fetches next 3 queued tracks from Spotify Web API or returns fallback."""

    FALLBACK = "Up next: unavailable"

    def __init__(self, access_token: Optional[str] = None, refresh_token: str = "",
                 client_id: str = "", client_secret: str = "") -> None:
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.last_tracks: List[Dict[str, str]] = []

    def configured(self) -> bool:
        return bool(self.access_token or (self.refresh_token and self.client_id and self.client_secret))

    def refresh_access_token(self) -> bool:
        """OAuth refresh-token grant; keeps the queue working after the 1h token expiry."""
        if not (self.refresh_token and self.client_id and self.client_secret):
            return False
        import base64
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.refresh_token}).encode()
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        req = urllib.request.Request("https://accounts.spotify.com/api/token", data=body,
                                     headers={"Authorization": f"Basic {auth}",
                                              "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            self.access_token = data.get("access_token") or self.access_token
            return bool(data.get("access_token"))
        except Exception:
            return False

    def skip_forward(self, count: int) -> bool:
        """Skip ``count`` tracks via the Web API (jump to the Nth queued song)."""
        if not self.access_token:
            return False
        ok = True
        for _ in range(max(1, count)):
            req = urllib.request.Request("https://api.spotify.com/v1/me/player/next", data=b"", method="POST",
                                         headers={"Authorization": f"Bearer {self.access_token}"})
            try:
                urllib.request.urlopen(req, timeout=5.0).close()
            except Exception:
                ok = False
                break
        return ok

    def fetch_up_next(self, limit: int = 3, _retry: bool = True) -> Tuple[List[Dict[str, str]], str]:
        if not self.access_token and not self.refresh_access_token():
            return [], self.FALLBACK
        req = urllib.request.Request(
            "https://api.spotify.com/v1/me/player/queue",
            headers={"Authorization": f"Bearer {self.access_token}", "User-Agent": "OriginIsland/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            tracks = []
            for item in (data.get("queue") or [])[:limit]:
                artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []))
                tracks.append({"title": item.get("name", "Unknown"), "artist": artists})
            self.last_tracks = tracks
            return tracks, "" if tracks else self.FALLBACK
        except urllib.error.HTTPError as e:
            if e.code == 401 and _retry and self.refresh_access_token():
                return self.fetch_up_next(limit, _retry=False)
            return [], self.FALLBACK
        except Exception:
            return [], self.FALLBACK




# ── #20 Split bubble window (goo/metaball split & merge) ─────────────────────

class IslandBubble(QWidget):
    """Small round bubble beside the pill showing the 2nd live activity.

    The window spans the gap to the pill so the metaball 'neck' can be drawn
    while splitting/merging. Clicking it swaps which activity is in the pill.
    """

    GAP = 10.0

    def __init__(self, island) -> None:
        super().__init__(None)
        self._island = island
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.progress = 0.0   # 0 merged .. 1 fully split
        self.target = 0.0
        self.activity = None
        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._step)

    def set_target(self, on: bool, activity) -> None:
        self.activity = activity if on else self.activity
        self.target = 1.0 if on else 0.0
        if on and not self.isVisible():
            self.progress = 0.0
            self.show()
        if not self._anim.isActive() and abs(self.target - self.progress) > 0.001:
            self._anim.start()
        self.update()

    def _step(self) -> None:
        # Springy ease towards target (~350 ms)
        self.progress += (self.target - self.progress) * 0.14
        if abs(self.target - self.progress) < 0.004:
            self.progress = self.target
            self._anim.stop()
            if self.target == 0.0:
                self.hide()
        self.update()

    def place(self, island_rect, pill_h: int) -> None:
        d = int(pill_h)
        w = int(self.GAP + d + 6)
        self.setGeometry(island_rect.right() + 1, island_rect.top(), w, d + 6)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        d = float(self.height() - 6)
        prog = self.progress
        ease = 1.0 - (1.0 - prog) ** 3
        # Bubble slides out from the pill's edge and grows
        r_full = d / 2.0
        r = r_full * (0.35 + 0.65 * ease)
        cx = -r_full + (self.GAP + r_full + r_full) * ease
        cx = max(r, cx)
        cy = 3.0 + d / 2.0
        body = QColor(0, 0, 0, 245)

        path = QPainterPath()
        path.addEllipse(QPointF(cx, cy), r, r)
        # Metaball neck: a pinched bridge back to the pill edge, thinning as it separates
        neck = max(0.0, 1.0 - ease * 1.15)
        if neck > 0.02:
            nh = d * 0.42 * neck + 2.0
            bridge = QPainterPath()
            bridge.moveTo(0, cy - nh)
            bridge.cubicTo(cx * 0.5, cy - nh * 0.35, cx * 0.5, cy - r * 0.6, cx, cy - r * 0.6)
            bridge.lineTo(cx, cy + r * 0.6)
            bridge.cubicTo(cx * 0.5, cy + r * 0.6, cx * 0.5, cy + nh * 0.35, 0, cy + nh)
            bridge.closeSubpath()
            path = path.united(bridge)
        p.fillPath(path, body)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.drawPath(path)

        act = self.activity
        if act is not None and ease > 0.5:
            alpha = int(255 * min(1.0, (ease - 0.5) * 2.0))
            rr, gg, bb = act.accent_rgb()
            col = QColor(rr, gg, bb, alpha)
            ring = QRectF(cx - r + 5, cy - r + 5, 2 * r - 10, 2 * r - 10)
            track = QColor(rr, gg, bb, int(alpha * 0.25))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(track, 2.2))
            p.drawEllipse(ring)
            prog_v = act.progress_value()
            if prog_v is not None:
                pen = QPen(col, 2.2)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(ring, 90 * 16, int(360 * 16 * max(0.0, min(1.0, prog_v))))
            txt = (act.value_text() or "")[:5]
            f = QFont("Segoe UI", 7, QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, alpha))
            p.drawText(ring, Qt.AlignmentFlag.AlignCenter, txt)
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._island is not None:
            self._island.cycle_live_activity()
            self._island._tick_visuals()


# ── #25 Secondary-monitor Island (mirrors the primary compact pill) ─────────

class SecondaryIsland(QWidget):
    W, H = 235, 40

    def __init__(self, primary, screen) -> None:
        super().__init__(None)
        self._primary = primary
        self._screen = screen
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self.update)
        self._timer.start()
        self.reposition()

    def reposition(self) -> None:
        g = self._screen.geometry()
        self.setGeometry(g.x() + (g.width() - self.W) // 2, g.y() + 8, self.W, self.H)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), h / 2.0, h / 2.0)
        p.fillPath(path, QColor(0, 0, 0, 240))
        p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        p.drawPath(path)
        prim = self._primary
        theme = {"text_primary": QColor(255, 255, 255), "text_secondary": QColor(160, 160, 165)}
        p.setClipPath(path)
        try:
            if prim._has_live_activity():
                prim._paint_live_activity_compact(p, theme, w, h)
            elif prim._is_genuine_music_playing() and getattr(prim, "_last_media_info", None):
                info = prim._last_media_info
                accent = getattr(prim, "_dynamic_accent_color", QColor(240, 181, 166))
                p.setPen(accent)
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
                fm = QFontMetrics(p.font())
                title = fm.elidedText(f"♪  {info.title} — {info.artist}", Qt.TextElideMode.ElideRight, w - 32)
                p.drawText(QRectF(16, 0, w - 32, h), Qt.AlignmentFlag.AlignCenter, title)
            else:
                p.setPen(QColor(255, 255, 255, 230))
                p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
                p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, time.strftime("%H:%M"))
        except Exception:
            pass
        p.end()

    def mousePressEvent(self, event) -> None:
        # Bring the main Island's expanded view up on click
        try:
            self._primary.switch_state(self._primary.STATE_MUSIC if self._primary._is_genuine_music_playing()
                                       else self._primary.STATE_CONTROL)
        except Exception:
            pass


# ── OriginIsland Mixin ───────────────────────────────────────────────────────

class VisualsMixin:
    """Mixed into OriginIsland for M6 (#11, #20, #21, #23, #25)."""

    def _visual_cfg(self, name: str, key: str, default=None):
        cfg = getattr(self, "_widget_cfg", None)
        return cfg(name, key, default) if cfg else default

    def _save_visual_cfg(self, name: str, key: str, value) -> None:
        st = getattr(self, "_settings", None)
        if not st:
            return
        try:
            widgets = dict(st.get("island_widgets", {}) or {})
            section = dict(widgets.get(name, {}) or {})
            section[key] = value
            widgets[name] = section
            st.set("island_widgets", widgets, save_now=True)
        except Exception:
            pass

    def _init_visuals(self) -> None:
        self.perch_coord = IslandPerchCoordinator()
        self.monitor_mgr = MultiMonitorIslandManager()
        sp = lambda k: str(self._visual_cfg("spotify", k, "") or os.environ.get(f"SPOTIFY_{k.upper()}", ""))
        self.spotify_queue = SpotifyQueueService(sp("access_token") or None, sp("refresh_token"),
                                                 sp("client_id"), sp("client_secret"))
        self.active_skin = "default"
        self._skin_cfg: Dict[str, object] = {}
        self._bubble: Optional[IslandBubble] = None
        self._secondary: Dict[str, SecondaryIsland] = {}
        if self._visual_cfg("perch", "enabled", False):
            self.perch_coord.perched_pet_id = "primary"

        skin = self._visual_cfg("skin", "name", "default") or "default"
        if skin != "default":
            QTimer.singleShot(0, lambda: self.set_skin(skin))

        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda *_: QTimer.singleShot(500, self.sync_secondary_islands))
            app.screenRemoved.connect(lambda *_: QTimer.singleShot(500, self.sync_secondary_islands))
        QTimer.singleShot(1500, self.sync_secondary_islands)

    # ── #23 Skins ──────────────────────────────────────────────────────────

    def set_skin(self, skin_name: str, pet_sprite_path: Optional[Path] = None) -> Dict[str, object]:
        if skin_name not in SKIN_PRESETS:
            skin_name = "default"
        self.active_skin = skin_name
        self._skin_cfg = dict(SKIN_PRESETS.get(skin_name, {}))
        if skin_name == "pet":
            path = pet_sprite_path or self._current_pet_sprite()
            self._skin_accent = extract_sprite_accent(path) if path else QColor(130, 190, 255)
        try:
            apply_windows_acrylic(int(self.winId()), bool(self._skin_cfg.get("blur")))
        except Exception:
            pass
        self._save_visual_cfg("skin", "name", skin_name)
        self.update()
        return self._skin_cfg

    def _current_pet_sprite(self) -> Optional[Path]:
        pet = "lion"
        try:
            pet = self._settings.get("selected_pet", "lion") if getattr(self, "_settings", None) else "lion"
        except Exception:
            pass
        root = Path(__file__).resolve().parent / "assets"
        for cand in list(root.glob(f"**/{pet}*/*.png"))[:1] + list(root.glob(f"**/{pet}*.png"))[:1]:
            return cand
        return None

    def _skin_radius(self, radius: float) -> float:
        if self.active_skin == "pixel":
            return min(radius, 4.0)
        return radius

    def _paint_skin_overlay(self, p: QPainter, path: QPainterPath, w: int, h: int) -> None:
        skin = self.active_skin
        if skin in ("default", ""):
            return
        beat = float(getattr(self, "_ambient_beat_energy", 0.0) or 0.0)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, skin != "pixel")
        if skin == "neon" or skin == "pet":
            base = getattr(self, "_skin_accent", None) if skin == "pet" else None
            if base is None:
                base = getattr(self, "_dynamic_accent_color", QColor(0, 240, 255))
                if base.saturation() < 40:
                    base = QColor(0, 240, 255)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for width, alpha in ((7.0, 22), (4.0, 45), (1.6, 200)):
                c = QColor(base)
                c.setAlpha(min(255, int(alpha * (1.0 + beat * 0.8))))
                p.setPen(QPen(c, width))
                p.drawPath(path)
        elif skin == "glass":
            g = QRadialGradient(QPointF(w * 0.3, -h * 0.2), max(w, h) * 0.9)
            g.setColorAt(0.0, QColor(255, 255, 255, 34))
            g.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setClipPath(path)
            p.fillPath(path, g)
            p.setClipping(False)
            p.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
            p.drawPath(path)
        elif skin == "pixel":
            # Blocky 2px stepped border with a dither-style inner line
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 170), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap,
                          Qt.PenJoinStyle.MiterJoin))
            p.drawPath(path)
            p.setPen(QPen(QColor(255, 255, 255, 40), 2.0, Qt.PenStyle.DotLine))
            p.drawRect(QRectF(4, 4, w - 8, h - 8))
        p.restore()

    # ── #20 Splitting Island ───────────────────────────────────────────────

    def _tick_visuals(self) -> None:
        am = getattr(self, "activity_manager", None)
        live = am.live() if am is not None else []
        want = (len(live) >= 2 and self.isVisible() and self._state == self.STATE_COMPACT
                and not getattr(self, "_is_retracted", False) and not getattr(self, "_is_morphing", False)
                and bool(self._visual_cfg("split", "enabled", True)))
        if want and self._bubble is None:
            self._bubble = IslandBubble(self)
        if self._bubble is not None:
            off = getattr(self, "_activity_swap_offset", 0)
            second = live[(off + 1) % len(live)] if len(live) >= 2 else None
            self._bubble.place(self.geometry(), self.height())
            self._bubble.set_target(want, second)

        # Secondary islands mirror at ~10 fps on their own timers; nothing to do here.

    # ── #21 Pet perch ──────────────────────────────────────────────────────

    def pet_is_perched(self) -> bool:
        return self.perch_coord.perched_pet_id is not None

    def set_pet_perched(self, on: bool) -> None:
        self.perch_coord.perched_pet_id = "primary" if on else None
        self._save_visual_cfg("perch", "enabled", bool(on))

    def perch_anchor(self, pet_size: int) -> Optional[Tuple[float, float]]:
        """Global (x, y) for the perched pet, or None when not perched.

        Sits on the pill's top edge; when the Island hugs the top of the screen
        it dangles from the bottom edge instead. When the Island expands the
        pet shuffles to the right corner and peeks over it.
        """
        if not self.pet_is_perched() or not self.isVisible():
            return None
        g = self.geometry()
        expanded = self._state != self.STATE_COMPACT
        screen = self.screen().geometry() if self.screen() else None
        top_room = g.top() - (screen.top() if screen else 0)
        if expanded:
            x = g.right() - pet_size * 0.75
        else:
            x = g.left() + (g.width() - pet_size) / 2.0
        if top_room >= pet_size * 0.7:
            y = g.top() - pet_size * 0.78
        else:
            y = g.bottom() - pet_size * 0.30
        return float(x), float(y)

    # ── #25 Second-monitor islands ────────────────────────────────────────

    def sync_secondary_islands(self) -> None:
        mode = str(self._visual_cfg("monitors", "mode", "primary") or "primary")
        chosen = list(self._visual_cfg("monitors", "screens", []) or [])
        wanted = {s.name(): s for s in self.monitor_mgr.target_screens(mode, chosen)}
        for name in list(self._secondary):
            if name not in wanted:
                self._secondary.pop(name).deleteLater()
        for name, scr in wanted.items():
            if name not in self._secondary:
                win = SecondaryIsland(self, scr)
                self._secondary[name] = win
                win.show()
            else:
                self._secondary[name].reposition()

    def set_monitor_mode(self, mode: str) -> None:
        self._save_visual_cfg("monitors", "mode", mode)
        self.sync_secondary_islands()

    # ── #11 Spotify queue preview ─────────────────────────────────────────

    def _refresh_up_next(self) -> None:
        if not self.spotify_queue.configured():
            self._up_next_text = SpotifyQueueService.FALLBACK
            return
        from island_fetch import shared_fetch

        def _done(res) -> None:
            tracks, fallback = res if isinstance(res, tuple) else ([], SpotifyQueueService.FALLBACK)
            if tracks:
                self._up_next_text = "Up next:\n" + "\n".join(
                    f"{i + 1}. {t['title']} — {t['artist']}" for i, t in enumerate(tracks))
                if getattr(self, "_hovered_btn", None) == "next":
                    self.setToolTip(self._up_next_text)
            else:
                self._up_next_text = fallback

        shared_fetch().fetch_async("spotify:queue", self.spotify_queue.fetch_up_next, ttl_seconds=15.0, on_done=_done)

    def on_hover_button_changed(self, name: Optional[str]) -> None:
        if name == "next":
            self._refresh_up_next()
            self.setToolTip(getattr(self, "_up_next_text", SpotifyQueueService.FALLBACK)
                            + ("\n(Ctrl+click to pick)" if self.spotify_queue.configured() else ""))
        elif name == "compact_pill" and hasattr(self, "privacy_tooltip") and self.privacy_tooltip():
            self.setToolTip(self.privacy_tooltip())
        else:
            self.setToolTip("")

    def next_or_queue_menu(self) -> None:
        """Next button: Ctrl+click opens the up-next list and jumps to the picked song."""
        mods = QApplication.keyboardModifiers()
        tracks = list(self.spotify_queue.last_tracks)
        if (mods & Qt.KeyboardModifier.ControlModifier) and tracks:
            m = QMenu(self)
            for i, t in enumerate(tracks):
                act = m.addAction(f"{i + 1}. {t['title']} — {t['artist']}")
                act.triggered.connect(lambda _=False, n=i + 1: self._skip_to_queue(n))
            m.exec(QCursor.pos())
            return
        self._media.next_track()

    def _skip_to_queue(self, n: int) -> None:
        from island_fetch import shared_fetch
        shared_fetch().fetch_async(f"spotify:skip:{time.time()}", lambda: self.spotify_queue.skip_forward(n),
                                   ttl_seconds=0.0, force=True)
