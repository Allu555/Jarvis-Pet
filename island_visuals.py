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
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QGuiApplication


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

    def __init__(self, access_token: Optional[str] = None) -> None:
        self.access_token = access_token

    def fetch_up_next(self, limit: int = 3) -> Tuple[List[Dict[str, str]], str]:
        if not self.access_token:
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
            return tracks, "" if tracks else self.FALLBACK
        except Exception:
            return [], self.FALLBACK


class VisualsMixin:
    """Mixed into OriginIsland for M6 (#11, #20, #21, #23, #25)."""

    def _init_visuals(self) -> None:
        self.perch_coord = IslandPerchCoordinator()
        self.monitor_mgr = MultiMonitorIslandManager()
        self.spotify_queue = SpotifyQueueService()
        self.active_skin = "glass"

    def set_skin(self, skin_name: str, pet_sprite_path: Optional[Path] = None) -> Dict[str, object]:
        cfg = dict(SKIN_PRESETS.get(skin_name, SKIN_PRESETS["glass"]))
        self.active_skin = skin_name if skin_name in SKIN_PRESETS else "glass"
        if self.active_skin == "pet" and pet_sprite_path is not None:
            self._dynamic_accent_color = extract_sprite_accent(pet_sprite_path)
        if cfg.get("blur"):
            apply_windows_acrylic(int(self.winId()), True)
        self.update()
        return cfg
