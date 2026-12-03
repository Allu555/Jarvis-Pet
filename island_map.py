"""
Real map tiles for the Origin Island Map tab.

Geocodes the weather location once (Open-Meteo geocoding, no API key), then
stitches Esri's keyless Dark Gray Canvas tiles (base + label layer) around it
into one image, fetched in the background and cached on disk. Nothing blocks
the UI.
"""

from __future__ import annotations

import json
import math
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap

from island_fetch import shared_fetch

CACHE_DIR = Path(os.environ.get("APPDATA", Path.home())) / "PixelPet" / "map_cache"
_ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/{layer}/MapServer/tile/{z}/{y}/{x}"
TILE_LAYERS = ("World_Dark_Gray_Base", "World_Dark_Gray_Reference")  # base, then labels on top
TILE_PX = 256
UA = "OriginIsland/1.0 (desktop pet)"
ATTRIBUTION = "Esri, HERE, Garmin, © OpenStreetMap"
MIN_ZOOM, MAX_ZOOM = 3, 18


def latlon_to_tile(lat: float, lon: float, zoom: int) -> Tuple[float, float]:
    """Fractional slippy-map tile coordinates for a lat/lon."""
    lat = max(-85.0511, min(85.0511, lat))
    n = 2 ** zoom
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, y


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
    # Open-Meteo matches on the city name; try the full string, then the first part
    for query in (place, place.split(",")[0].strip()):
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": query, "count": 1, "language": "en", "format": "json"})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res = (data.get("results") or [])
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
        return path.read_bytes()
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


def build_map_image(lat: float, lon: float, zoom: int, cols: int = 4, rows: int = 3) -> Optional[Tuple[QImage, float, float]]:
    """Stitch cols x rows tiles around the point. Returns (image, point_x, point_y) in image px."""
    fx, fy = latlon_to_tile(lat, lon, zoom)
    x0 = int(math.floor(fx - cols / 2.0 + 0.5))
    y0 = int(math.floor(fy - rows / 2.0 + 0.5))
    img = QImage(cols * TILE_PX, rows * TILE_PX, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(14, 14, 16))
    got = 0
    p = QPainter(img)
    for cx in range(cols):
        for cy in range(rows):
            for li, layer in enumerate(TILE_LAYERS):
                data = _fetch_tile(zoom, x0 + cx, y0 + cy, layer)
                if not data:
                    continue
                tile = QImage.fromData(data)
                if not tile.isNull():
                    p.drawImage(cx * TILE_PX, cy * TILE_PX, tile)
                    got += 1 if li == 0 else 0
    p.end()
    if got == 0:
        return None
    return img, (fx - x0) * TILE_PX, (fy - y0) * TILE_PX


class MapMixin:
    """Mixed into OriginIsland: real basemap behind the Map tab's route card."""

    def _map_location_name(self) -> str:
        try:
            return self._settings.get("weather_location", "") if getattr(self, "_settings", None) else ""
        except Exception:
            return ""

    def map_zoom(self) -> int:
        return int(getattr(self, "_map_zoom", 14))

    def set_map_zoom(self, zoom: int) -> None:
        self._map_zoom = max(MIN_ZOOM, min(MAX_ZOOM, int(zoom)))
        self._request_map()
        self.update()

    def _request_map(self) -> None:
        place = self._map_location_name()
        zoom = self.map_zoom()
        key = f"map:{place}:{zoom}"
        if getattr(self, "_map_key", None) == key and getattr(self, "_map_pixmap", None) is not None:
            return
        if getattr(self, "_map_pending", None) == key:
            return
        import time as _t
        if getattr(self, "_map_failed_at", 0.0) and _t.monotonic() - self._map_failed_at < 60.0:
            return
        self._map_pending = key

        def _work():
            ll = geocode(place)
            if ll is None:
                return None
            built = build_map_image(ll[0], ll[1], zoom)
            return (ll, built) if built else None

        def _done(res, _key=key):
            self._map_pending = None
            if not res:
                import time as _t
                self._map_failed_at = _t.monotonic()
                return
            ll, (img, px, py) = res
            self._map_key = _key
            self._map_latlon = ll
            self._map_pixmap = QPixmap.fromImage(img)
            self._map_point = (px, py)
            self._map_failed_at = 0.0
            self.update()

        shared_fetch().fetch_async(key, _work, ttl_seconds=3600.0, on_done=_done, force=True,
                                   on_error=lambda _m: setattr(self, "_map_pending", None))

    def paint_real_map(self, p: QPainter, rect: QRectF) -> bool:
        """Draw tiles centred on the location with a pulsing dot. False until loaded."""
        pm = getattr(self, "_map_pixmap", None)
        if pm is None:
            self._request_map()
            return False
        px, py = self._map_point
        scale = 1.0
        src_w, src_h = rect.width() / scale, rect.height() / scale
        src = QRectF(px - src_w / 2.0, py - src_h / 2.0, src_w, src_h)
        p.drawPixmap(rect, pm, src)

        # Soft vignette so overlays stay readable
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        top = QColor(0, 0, 0, 90)
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 30), top)
        p.fillRect(QRectF(rect.left(), rect.bottom() - 32, rect.width(), 32), QColor(0, 0, 0, 80))

        # You-are-here dot with accuracy halo and pulse
        import time as _t
        c = rect.center()
        t = (_t.monotonic() % 2.0) / 2.0
        halo = QColor(10, 132, 255, int(110 * (1.0 - t)))
        p.setBrush(halo)
        p.drawEllipse(c, 6 + 16 * t, 6 + 16 * t)
        p.setBrush(QColor(10, 132, 255, 50))
        p.drawEllipse(c, 13, 13)
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(c, 6.5, 6.5)
        p.setBrush(QColor(10, 132, 255))
        p.drawEllipse(c, 4.6, 4.6)

        # Attribution (required by OSM / CARTO)
        p.setFont(QFont("Segoe UI", 5.5))
        p.setPen(QColor(255, 255, 255, 130))
        p.drawText(QRectF(rect.left(), rect.top() + 28, rect.width() - 6, 10),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, ATTRIBUTION)
        p.restore()
        return True

    def open_real_map_in_browser(self) -> bool:
        ll = getattr(self, "_map_latlon", None)
        if not ll:
            return False
        import webbrowser
        webbrowser.open(f"https://www.openstreetmap.org/#map={self.map_zoom()}/{ll[0]:.5f}/{ll[1]:.5f}")
        return True
