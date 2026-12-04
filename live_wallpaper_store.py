"""
Settings for the live wallpaper, kept apart from the Qt code so JARVIS (a
separate process) can change the wallpaper by editing the same file. The pet
app notices the change within a couple of seconds.

State lives in %APPDATA%/PixelPet/live_wallpaper.json.
Videos dropped in %APPDATA%/PixelPet/live_wallpapers/ show up in the menu.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Tuple

_ROOT = Path(os.environ.get("APPDATA", str(Path.home()))) / "PixelPet"
CONFIG_PATH = _ROOT / "live_wallpaper.json"
LIBRARY_DIR = _ROOT / "live_wallpapers"
SNAPSHOT_DIR = _ROOT / "wallpapers"
CACHE_DIR = _ROOT / "live_cache"      # screen-sized copies of big videos

VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".avi", ".wmv", ".m4v", ".gif")

# key -> menu label. The shaders live in live_wallpaper.py.
SCENES = {
    "aurora": "Aurora Night 🌌",
    "nebula": "Nebula Clouds ☁️",
    "synthwave": "Synthwave Sunset 🌇",
    "bokeh": "Bokeh Lights ✨",
    "starfield": "Starfield 🚀",
    "ocean": "Ocean Waves 🌊",
}

FITS = {"fill": "Fill (crop)", "fit": "Fit (black bars)", "stretch": "Stretch"}
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
ROTATE_CHOICES = (0, 5, 15, 30, 60)
FPS_CHOICES = (15, 24, 30, 60)

DEFAULTS = {
    "enabled": False,
    "kind": "scene",          # "scene" | "video"
    "scene": "aurora",
    "path": "",               # video / gif file; the files next to it form the playlist
    "fit": "fill",
    "muted": True,
    "volume": 0.5,
    "speed": 1.0,
    "monitors": "all",        # "all" | "primary"
    "rotate_minutes": 0,      # change to the next video in the folder every N minutes
    "shuffle": False,
    "fps": 24,                # frames per second for scenes and videos
    "pause_covered": True,    # pause while a maximized / full-screen window hides it
    "pause_battery": True,    # pause while the laptop runs on battery
    "optimize": True,         # play a screen-sized 30 fps copy of 4K / 60 fps videos
    "paused": False,          # paused by hand
    "next_seq": 0,            # bumped by request("next"); the app skips once per bump
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    if cfg["scene"] not in SCENES:
        cfg["scene"] = "aurora"
    if cfg["fit"] not in FITS:
        cfg["fit"] = "fill"
    if cfg["kind"] not in ("scene", "video"):
        cfg["kind"] = "scene"
    if cfg["monitors"] not in ("all", "primary"):
        cfg["monitors"] = "all"
    try:
        cfg["speed"] = min(4.0, max(0.25, float(cfg["speed"])))
        cfg["volume"] = min(1.0, max(0.0, float(cfg["volume"])))
        cfg["fps"] = int(cfg["fps"]) if int(cfg["fps"]) in FPS_CHOICES else 24
        cfg["rotate_minutes"] = max(0, int(cfg["rotate_minutes"]))
        cfg["next_seq"] = int(cfg["next_seq"])
    except (TypeError, ValueError):
        cfg.update({k: DEFAULTS[k] for k in ("speed", "volume", "fps", "rotate_minutes", "next_seq")})
    return cfg


def save(cfg: dict) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except OSError as e:
        print(f"[live_wallpaper] could not save settings: {e}")


def is_video(path: str) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


def videos_in(folder: str) -> List[str]:
    try:
        return sorted((str(p) for p in Path(folder).iterdir() if p.is_file() and is_video(str(p))),
                      key=lambda s: s.lower())
    except OSError:
        return []


def library() -> List[str]:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    return videos_in(str(LIBRARY_DIR))


def _match_scene(text: str) -> str:
    t = text.lower()
    for key, label in SCENES.items():
        if key in t or label.lower().split(" ")[0] in t:
            return key
    return ""


def request(source: str) -> Tuple[bool, str]:
    """Change the wallpaper from outside the pet app (used by JARVIS).

    source: "off", "on", "pause", "resume", "next", a scene name
    (aurora, nebula, synthwave, bokeh, starfield, ocean), or the path of a
    video, GIF or folder of videos.
    """
    s = (source or "").strip().strip('"')
    cfg = load()
    low = s.lower()
    if low in ("off", "stop", "disable", "none"):
        cfg["enabled"] = False
        msg = "Live wallpaper turned off."
    elif low in ("on", "start", "enable", ""):
        cfg["enabled"], cfg["paused"] = True, False
        msg = "Live wallpaper turned on."
    elif low == "pause":
        cfg["paused"] = True
        msg = "Live wallpaper paused."
    elif low in ("resume", "play", "unpause"):
        cfg["enabled"], cfg["paused"] = True, False
        msg = "Live wallpaper resumed."
    elif low in ("next", "skip", "shuffle"):
        cfg["enabled"], cfg["paused"] = True, False
        cfg["next_seq"] = int(cfg.get("next_seq") or 0) + 1
        msg = "Switching to the next live wallpaper."
    elif os.path.isdir(s):
        vids = videos_in(s)
        if not vids:
            return False, f"No videos found in {s}."
        cfg.update(enabled=True, paused=False, kind="video", path=vids[0])
        msg = f"Playing {len(vids)} videos from {s} as the wallpaper."
    elif os.path.isfile(s):
        if not is_video(s):
            return False, f"{os.path.basename(s)} is not a video or GIF."
        cfg.update(enabled=True, paused=False, kind="video", path=s)
        msg = f"Live wallpaper set to {os.path.basename(s)}."
    else:
        scene = _match_scene(s)
        if not scene:
            return False, ("I don't know that wallpaper. Try a video path or one of: "
                           + ", ".join(SCENES) + ".")
        cfg.update(enabled=True, paused=False, kind="scene", scene=scene)
        msg = f"Live wallpaper set to {SCENES[scene]}."
    save(cfg)
    return True, msg
