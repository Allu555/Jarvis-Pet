"""
Interactive slippy map for the Origin Island Map tab.

* Geocodes the weather location once (Open-Meteo, no key).
* Esri Dark Gray Canvas tiles (base + labels, no key), each tile fetched once
  on a small dedicated thread pool, cached on disk and as QPixmaps in memory.
* Smooth interaction: drag to pan with inertia, wheel / double-click zoom that
  animates around the cursor, fractional zoom drawn by scaling the nearest
  tile level. Missing tiles are filled from cached lower-zoom tiles, so the
  map never flashes blank and painting never waits on the network.
"""

from __future__ import annotations

import json
import math
import os
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap

from island_fetch import shared_fetch

CACHE_DIR = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "map_cache"
_ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/{layer}/MapServer/tile/{z}/{y}/{x}"
TILE_LAYERS = ("World_Dark_Gray_Base", "World_Dark_Gray_Reference")  # base, then labels on top
TILE_PX = 256
UA = "OriginIsland/1.0 (desktop pet)"
ATTRIBUTION = "Esri, HERE, Garmin, © OpenStreetMap"
MIN_ZOOM, MAX_ZOOM = 3.0, 18.0
DEFAULT_ZOOM = 14.0
BG = QColor(36, 36, 38)


# ── projection helpers ──────────────────────────────────────────────────────

def latlon_to_norm(lat: float, lon: float) -> Tuple[float, float]:
    """Web-mercator coordinates normalised to 0..1."""
    lat = max(-85.0511, min(85.0511, lat))
    x = (lon + 180.0) / 360.0
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0
    return x, y


def latlon_to_tile(lat: float, lon: float, zoom: int) -> Tuple[float, float]:
    x, y = latlon_to_norm(lat, lon)
    n = 2 ** zoom
    return x * n, y * n


def norm_to_latlon(x: float, y: float) -> Tuple[float, float]:
    lon = x * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y))))
    return lat, lon


# ── geocoding & tile download (worker threads) ──────────────────────────────

def geocode(place: str) -> Optional[Tuple[float, float]]:
    """Place name -> (lat, lon), cached on disk."""
    place = (place or "").strip()
    if not place:
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / "geocode.json"
    try:
        cache: Dict[str, list] = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    if place in cache:
        return tuple(cache[place])  # type: ignore[return-value]
    for query in (place, place.split(",")[0].strip()):
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": query, "count": 1, "language": "en", "format": "json"})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res = data.get("results") or []
            if res:
                ll = (float(res[0]["latitude"]), float(res[0]["longitude"]))
                cache[place] = list(ll)
                cache_file.write_text(json.dumps(cache), encoding="utf-8")
                return ll
        except Exception:
            continue
    return None


def _fetch_tile(z: int, x: int, y: int, layer: str = TILE_LAYERS[0]) -> Optional[bytes]:
    n = 2 ** z
    x %= n
    if not 0 <= y < n:
        return None
    path = CACHE_DIR / "tiles" / layer / str(z) / str(x) / f"{y}.png"
    if path.exists():
        try:
            return path.read_bytes()
        except OSError:
            return None
    url = _ESRI.format(layer=layer, z=z, x=x, y=y)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = resp.read()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data
    except Exception:
        return None


def load_tile_image(z: int, x: int, y: int) -> Optional[QImage]:
    """Base + label layers composited into one 256px image (worker thread)."""
    base = _fetch_tile(z, x, y, TILE_LAYERS[0])
    if not base:
        return None
    img = QImage.fromData(base).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if img.isNull():
        return None
    labels = _fetch_tile(z, x, y, TILE_LAYERS[1])
    if labels:
        lab = QImage.fromData(labels)
        if not lab.isNull():
            p = QPainter(img)
            p.drawImage(0, 0, lab)
            p.end()
    return img


def build_map_image(lat: float, lon: float, zoom: int, cols: int = 4, rows: int = 3):
    """Stitch a static block of tiles (kept for tests / offline snapshots)."""
    fx, fy = latlon_to_tile(lat, lon, zoom)
    x0 = int(math.floor(fx - cols / 2.0 + 0.5))
    y0 = int(math.floor(fy - rows / 2.0 + 0.5))
    img = QImage(cols * TILE_PX, rows * TILE_PX, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(BG)
    got = 0
    p = QPainter(img)
    for cx in range(cols):
        for cy in range(rows):
            t = load_tile_image(zoom, x0 + cx, y0 + cy)
            if t is not None:
                p.drawImage(cx * TILE_PX, cy * TILE_PX, t)
                got += 1
    p.end()
    if got == 0:
        return None
    return img, (fx - x0) * TILE_PX, (fy - y0) * TILE_PX


class _TileSignals(QObject):
    ready = Signal(object, object)  # key, QImage | None


class _TileTask(QRunnable):
    def __init__(self, key, signals: _TileSignals) -> None:
        super().__init__()
        self._key = key
        self._signals = signals

    def run(self) -> None:
        z, x, y = self._key
        try:
            img = load_tile_image(z, x, y)
        except Exception:
            img = None
        self._signals.ready.emit(self._key, img)


class TileStore:
    """In-memory LRU of tile pixmaps + bounded background loader."""

    MAX_TILES = 160   # ~40 MB worst case; plenty for smooth panning

    def __init__(self, on_change) -> None:
        self._tiles: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._pending: set = set()
        self._failed: Dict[tuple, float] = {}
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(6)
        self._signals = _TileSignals()  # lives as long as the store
        self._signals.ready.connect(self._on_ready)
        self._on_change = on_change

    def get(self, key) -> Optional[QPixmap]:
        pm = self._tiles.get(key)
        if pm is not None:
            self._tiles.move_to_end(key)
        return pm

    def request(self, key) -> None:
        if key in self._tiles or key in self._pending:
            return
        if time.monotonic() - self._failed.get(key, -1e9) < 30.0:
            return
        z, x, y = key
        if z < 0 or not 0 <= y < 2 ** z:
            return
        self._pending.add(key)
        self._pool.start(_TileTask(key, self._signals))

    def _on_ready(self, key, img) -> None:
        self._pending.discard(key)
        if img is None:
            self._failed[key] = time.monotonic()
            return
        self._tiles[key] = QPixmap.fromImage(img)
        while len(self._tiles) > self.MAX_TILES:
            self._tiles.popitem(last=False)
        self._on_change()


# ── OriginIsland mixin ──────────────────────────────────────────────────────

class MapMixin:
    """Interactive real map inside the Map tab."""

    def _map_init_state(self) -> None:
        if getattr(self, "_mv_ready", False):
            return
        self._mv_ready = True
        self._mv_store = TileStore(self.update)
        self._mv_zoom = DEFAULT_ZOOM          # current (animated) zoom
        self._mv_zoom_target = DEFAULT_ZOOM
        self._mv_zoom_anchor = (0.0, 0.0)     # screen offset from centre kept fixed while zooming
        self._mv_center: Optional[Tuple[float, float]] = None  # normalised mercator
        self._mv_home: Optional[Tuple[float, float]] = None
        self._mv_vel = (0.0, 0.0)             # px/s pan inertia
        self._mv_drag: Optional[dict] = None
        self._mv_rect: Optional[QRectF] = None
        self._mv_last_tick = time.monotonic()
        self._mv_recenter: Optional[Tuple[float, float]] = None
        self._mv_place: Optional[str] = None

    def _map_location_name(self) -> str:
        try:
            return self._settings.get("weather_location", "") if getattr(self, "_settings", None) else ""
        except Exception:
            return ""

    def _map_geocode(self) -> None:
        place = self._map_location_name()
        if self._mv_place == place:
            return
        self._mv_place = place

        def _done(ll) -> None:
            if not ll:
                self._mv_place = None   # retry on a later paint
                return
            home = latlon_to_norm(*ll)
            self._mv_home = home
            self._map_latlon = ll
            if self._mv_center is None:
                self._mv_center = home
            self.update()

        shared_fetch().fetch_async(f"geocode:{place}", lambda: geocode(place), ttl_seconds=86400.0,
                                   on_done=_done)

    # ── public helpers ──
    def map_zoom(self) -> int:
        self._map_init_state()
        return int(round(self._mv_zoom))

    def set_map_zoom(self, zoom: float, anchor: Tuple[float, float] = (0.0, 0.0)) -> None:
        self._map_init_state()
        self._mv_zoom_target = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        self._mv_zoom_anchor = anchor
        self._wake_timer()

    def map_recenter(self) -> None:
        self._map_init_state()
        if self._mv_home is not None:
            self._mv_recenter = self._mv_home
            self._mv_vel = (0.0, 0.0)
            self._mv_zoom_target = DEFAULT_ZOOM
            self._mv_zoom_anchor = (0.0, 0.0)
            self._wake_timer()

    def open_real_map_in_browser(self) -> bool:
        self._map_init_state()
        if self._mv_center is None:
            return False
        lat, lon = norm_to_latlon(*self._mv_center)
        import webbrowser
        webbrowser.open(f"https://www.openstreetmap.org/#map={self.map_zoom()}/{lat:.5f}/{lon:.5f}")
        return True

    # ── animation (every render tick while the map tab is open) ──
    def map_tick(self) -> bool:
        """Advance inertia / zoom / recenter animations. True while still moving."""
        self._map_init_state()
        now = time.monotonic()
        dt = min(0.05, max(0.0, now - self._mv_last_tick))
        self._mv_last_tick = now
        if self._mv_center is None:
            return False
        moving = False

        dz = self._mv_zoom_target - self._mv_zoom
        if abs(dz) > 0.001:
            old = self._mv_zoom
            self._mv_zoom = old + dz * min(1.0, dt * 14.0)
            ax, ay = self._mv_zoom_anchor
            wo = TILE_PX * (2 ** old)
            wn = TILE_PX * (2 ** self._mv_zoom)
            cx, cy = self._mv_center
            self._mv_center = (cx + ax / wo - ax / wn, cy + ay / wo - ay / wn)
            moving = True
        else:
            self._mv_zoom = self._mv_zoom_target

        world = TILE_PX * (2 ** self._mv_zoom)
        if self._mv_recenter is not None:
            cx, cy = self._mv_center
            hx, hy = self._mv_recenter
            k = min(1.0, dt * 9.0)
            self._mv_center = (cx + (hx - cx) * k, cy + (hy - cy) * k)
            if abs(hx - cx) * world < 0.5 and abs(hy - cy) * world < 0.5:
                self._mv_center = self._mv_recenter
                self._mv_recenter = None
            moving = True

        vx, vy = self._mv_vel
        if self._mv_drag is None and (abs(vx) > 4 or abs(vy) > 4):
            cx, cy = self._mv_center
            self._mv_center = (cx - vx * dt / world, min(1.0, max(0.0, cy - vy * dt / world)))
            decay = math.exp(-dt * 5.5)
            self._mv_vel = (vx * decay, vy * decay)
            moving = True
        elif self._mv_drag is None:
            self._mv_vel = (0.0, 0.0)
        return moving

    # ── input ──
    def _map_hit_area(self, pos) -> bool:
        r = getattr(self, "_mv_rect", None)
        if r is None or self._state != self.STATE_MAP:
            return False
        pt = QPointF(pos)
        if not r.contains(pt):
            return False
        # keep the chip row and the location pill clickable
        if pt.y() > r.bottom() - 28 or (pt.y() < r.top() + 28 and pt.x() < r.left() + r.width() * 0.75):
            return False
        return True

    def map_press(self, pos) -> None:
        self._map_init_state()
        if self._map_hit_area(pos) and self._mv_center is not None:
            self._mv_drag = {"start": QPointF(pos), "last": QPointF(pos), "t": time.monotonic(), "moved": False}
            self._mv_vel = (0.0, 0.0)
            self._mv_recenter = None

    def map_move(self, pos) -> bool:
        d = getattr(self, "_mv_drag", None)
        if d is None or self._mv_center is None:
            return False
        pt = QPointF(pos)
        if not d["moved"] and (pt - d["start"]).manhattanLength() < 4:
            return False
        d["moved"] = True
        now = time.monotonic()
        dx, dy = pt.x() - d["last"].x(), pt.y() - d["last"].y()
        world = TILE_PX * (2 ** self._mv_zoom)
        cx, cy = self._mv_center
        self._mv_center = (cx - dx / world, min(1.0, max(0.0, cy - dy / world)))
        dt = max(1e-3, now - d["t"])
        vx, vy = self._mv_vel
        self._mv_vel = (vx * 0.5 + 0.5 * dx / dt, vy * 0.5 + 0.5 * dy / dt)
        d["last"], d["t"] = pt, now
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._wake_timer()
        self.update()
        return True

    def map_release(self) -> bool:
        """True if the press was a drag (so it must not also count as a click)."""
        d = getattr(self, "_mv_drag", None)
        self._mv_drag = None
        if d is None:
            return False
        if d["moved"]:
            if time.monotonic() - d["t"] > 0.08:   # paused before letting go: no fling
                self._mv_vel = (0.0, 0.0)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._wake_timer()
            return True
        return False

    def map_wheel(self, pos, delta: int) -> bool:
        r = getattr(self, "_mv_rect", None)
        if r is None or self._state != self.STATE_MAP or not r.contains(QPointF(pos)):
            return False
        if self._mv_center is None:
            return False
        c = r.center()
        self.set_map_zoom(self._mv_zoom_target + 0.5 * (delta / 120.0), (pos.x() - c.x(), pos.y() - c.y()))
        return True

    def map_double_click(self, pos) -> bool:
        if not self._map_hit_area(pos) or self._mv_center is None:
            return False
        c = self._mv_rect.center()
        self.set_map_zoom(round(self._mv_zoom_target) + 1, (pos.x() - c.x(), pos.y() - c.y()))
        return True

    # ── painting ──
    def paint_real_map(self, p: QPainter, rect: QRectF) -> bool:
        self._map_init_state()
        self._map_geocode()
        self._mv_rect = QRectF(rect)
        if self._mv_center is None:
            return False

        zf = self._mv_zoom
        z = int(max(0, min(MAX_ZOOM, math.floor(zf + 0.35))))   # bias to sharper tiles
        scale = 2 ** (zf - z)
        ts = TILE_PX * scale
        n = 2 ** z
        cx, cy = self._mv_center[0] * TILE_PX * n, self._mv_center[1] * TILE_PX * n
        ox, oy = rect.center().x(), rect.center().y()

        p.save()
        p.fillRect(rect, BG)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, abs(scale - 1.0) > 0.01)

        tx0 = math.floor((cx - (ox - rect.left()) / scale) / TILE_PX)
        tx1 = math.floor((cx + (rect.right() - ox) / scale) / TILE_PX)
        ty0 = max(0, math.floor((cy - (oy - rect.top()) / scale) / TILE_PX))
        ty1 = min(n - 1, math.floor((cy + (rect.bottom() - oy) / scale) / TILE_PX))
        store = self._mv_store
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                key = (z, tx % n, ty)
                dest = QRectF(ox + (tx * TILE_PX - cx) * scale, oy + (ty * TILE_PX - cy) * scale, ts + 0.5, ts + 0.5)
                pm = store.get(key)
                if pm is not None:
                    p.drawPixmap(dest, pm, QRectF(0, 0, pm.width(), pm.height()))
                    continue
                store.request(key)
                # Fallback: stretch a cached ancestor tile while this one loads
                for d in range(1, 6):
                    if z - d < 0:
                        break
                    parent = store.get((z - d, (tx % n) >> d, ty >> d))
                    if parent is not None:
                        size = parent.width() / (2 ** d)
                        sx = ((tx % n) % (2 ** d)) * size
                        sy = (ty % (2 ** d)) * size
                        p.drawPixmap(dest, parent, QRectF(sx, sy, size, size))
                        break

        if self._mv_home is not None:
            hx = ox + (self._mv_home[0] * TILE_PX * n - cx) * scale
            hy = oy + (self._mv_home[1] * TILE_PX * n - cy) * scale
            if rect.adjusted(-20, -20, 20, 20).contains(QPointF(hx, hy)):
                t = (time.monotonic() % 2.0) / 2.0
                c = QPointF(hx, hy)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(10, 132, 255, int(110 * (1.0 - t))))
                p.drawEllipse(c, 6 + 14 * t, 6 + 14 * t)
                p.setBrush(QColor(255, 255, 255))
                p.drawEllipse(c, 6.5, 6.5)
                p.setBrush(QColor(10, 132, 255))
                p.drawEllipse(c, 4.6, 4.6)

        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 30), QColor(0, 0, 0, 70))
        p.fillRect(QRectF(rect.left(), rect.bottom() - 32, rect.width(), 32), QColor(0, 0, 0, 70))

        # Attribution: bottom-right just above the chips (required by Esri / OSM)
        p.setFont(QFont("Segoe UI", 5.5))
        p.setPen(QColor(255, 255, 255, 120))
        p.drawText(QRectF(rect.left(), rect.bottom() - 38, rect.width() - 8, 10),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, ATTRIBUTION)
        p.restore()

        # Prefetch the next zoom level around the centre when idle (instant zoom-in)
        if self._mv_drag is None and abs(self._mv_zoom_target - zf) < 0.01 and z + 1 <= MAX_ZOOM:
            n2 = 2 ** (z + 1)
            ccx, ccy = int(self._mv_center[0] * n2), int(self._mv_center[1] * n2)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    store.request((z + 1, (ccx + dx) % n2, ccy + dy))
        return True
