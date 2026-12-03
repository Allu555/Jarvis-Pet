"""
Phase 3 Productivity & Quick Command Bar for Origin Island (M3):
  • #15 Drag-and-drop shelf helpers (zip, image convert via Pillow, PDF merge)
  • #16 Screenshot folder watcher (%USERPROFILE%/Pictures/Screenshots)
  • #17 Clipboard history (20 items) + password-like string filter + is.gd shortener
  • #27 Inline JARVIS answers (<= 140 chars inline vs full-answer chip)
  • #28 Quick command bar (math AST, timers, '>' JARVIS, Start Menu .lnk fuzzy match)
"""

from __future__ import annotations

import ast
import difflib
import operator
import os
import re
import time
import urllib.parse
import urllib.request
import zipfile
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Tuple

from PIL import Image


# ── #15 Shelf File Actions ───────────────────────────────────────────────────

def zip_files(paths: List[Path], dest_zip: Optional[Path] = None) -> Path:
    """Bundle ``paths`` into a zip archive and return its path."""
    items = [Path(p) for p in paths if Path(p).exists()]
    if not items:
        raise ValueError("No existing files to zip")
    if dest_zip is None:
        base = items[0].stem if len(items) == 1 else "bundle"
        dest_zip = items[0].parent / f"{base}_{int(time.time())}.zip"
    with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in items:
            if p.is_file():
                zf.write(p, arcname=p.name)
    return dest_zip


def convert_image(src_path: Path, target_fmt: str = "png") -> Path:
    """Convert image to ``target_fmt`` ('png', 'jpg', 'webp', 'bmp')."""
    src = Path(src_path)
    fmt_clean = target_fmt.lower().lstrip(".")
    pil_fmt = "JPEG" if fmt_clean in ("jpg", "jpeg") else fmt_clean.upper()
    out = src.with_suffix(f".{fmt_clean}")
    if out == src:
        out = src.with_name(f"{src.stem}_converted.{fmt_clean}")
    with Image.open(src) as im:
        if pil_fmt == "JPEG" and im.mode in ("RGBA", "P"):
            im = im.convert("RGB")
        im.save(out, format=pil_fmt)
    return out


def merge_pdfs(paths: List[Path], dest_pdf: Optional[Path] = None) -> Path:
    """Merge PDF files using pypdf if installed."""
    try:
        from pypdf import PdfWriter
    except ImportError as exc:
        raise RuntimeError("pypdf is not installed") from exc
    items = [Path(p) for p in paths if Path(p).exists() and Path(p).suffix.lower() == ".pdf"]
    if len(items) < 2:
        raise ValueError("Need at least 2 PDF files to merge")
    if dest_pdf is None:
        dest_pdf = items[0].parent / f"merged_{int(time.time())}.pdf"
    writer = PdfWriter()
    for p in items:
        writer.append(str(p))
    with open(dest_pdf, "wb") as f:
        writer.write(f)
    return dest_pdf


# ── #16 Screenshot Watcher ───────────────────────────────────────────────────

class ScreenshotWatcher:
    """Polls Pictures/Screenshots for newly created image files."""

    def __init__(self, folder: Optional[Path] = None) -> None:
        self.folder = folder or (Path.home() / "Pictures" / "Screenshots")
        self._seen: set[str] = set()
        self.latest_path: Optional[Path] = None
        self._initialized = False

    def poll(self) -> Optional[Path]:
        if not self.folder.exists():
            return None
        files = [
            p for p in self.folder.iterdir()
            if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")
        ]
        if not self._initialized:
            self._seen = {p.name for p in files}
            self._initialized = True
            return None
        new_files = [p for p in files if p.name not in self._seen]
        if not new_files:
            return None
        for p in new_files:
            self._seen.add(p.name)
        newest = max(new_files, key=lambda p: p.stat().st_mtime)
        self.latest_path = newest
        return newest


# ── #17 Clipboard History & Password Filter ──────────────────────────────────

def looks_like_password(text: str) -> bool:
    """Heuristic filter so copied passwords/tokens are skipped from history."""
    if not text:
        return True
    s = text.strip()
    if not s or any(ch.isspace() for ch in s):
        return False
    if s.startswith(("http://", "https://", "file://")):
        return False
    if len(s) >= 16:
        has_upper = any(c.isupper() for c in s)
        has_lower = any(c.islower() for c in s)
        has_digit = any(c.isdigit() for c in s)
        has_sym = any(not c.isalnum() for c in s)
        classes = sum((has_upper, has_lower, has_digit, has_sym))
        if classes >= 3:
            return True
    return False


class ClipboardHistory:
    """Keeps the last 20 non-sensitive clipboard text items."""

    def __init__(self, maxlen: int = 20) -> None:
        self.items: Deque[str] = deque(maxlen=maxlen)

    def add(self, text: str) -> bool:
        if not text or not text.strip() or looks_like_password(text):
            return False
        s = text.strip()
        if s in self.items:
            self.items.remove(s)
        self.items.appendleft(s)
        return True


def shorten_url_isgd(url: str, timeout: float = 4.0) -> str:
    """Shorten URL using is.gd simple API."""
    q = urllib.parse.urlencode({"format": "simple", "url": url})
    req = urllib.request.Request(f"https://is.gd/create.php?{q}", headers={"User-Agent": "OriginIsland/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace").strip()


# ── #27 Inline JARVIS Answers ────────────────────────────────────────────────

def split_jarvis_reply(text: str, limit: int = 140) -> Tuple[bool, str]:
    """Return (is_inline, display_text). Replies <= 140 chars fit inline in Island."""
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return True, clean
    return False, clean[: limit - 1].rstrip() + "…"


# ── #28 Quick Command Bar (Math + Timers + Apps + JARVIS) ────────────────────

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval_math(expr: str) -> Optional[float]:
    """Evaluate simple arithmetic expressions safely via AST."""
    s = (expr or "").strip()
    if not s or not re.fullmatch(r"[\d\s\+\-\*/%\.\(\)\^]+", s):
        return None
    s = s.replace("^", "**")
    try:
        node = ast.parse(s, mode="eval").body
    except SyntaxError:
        return None

    def _eval(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SAFE_OPS:
            return _SAFE_OPS[type(n.op)](_eval(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_OPS:
            if isinstance(n.op, ast.Pow):
                right = _eval(n.right)
                if abs(right) > 100:
                    raise ValueError("exponent too large")
            return _SAFE_OPS[type(n.op)](_eval(n.left), _eval(n.right))
        raise ValueError("unsupported expression")

    try:
        val = _eval(node)
        return round(val, 8)
    except Exception:
        return None


def index_start_menu_apps() -> Dict[str, Path]:
    """Scan Windows Start Menu .lnk shortcuts -> {lowercase_name: Path}."""
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    apps: Dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        for lnk in root.rglob("*.lnk"):
            key = lnk.stem.lower()
            apps.setdefault(key, lnk)
    return apps


def fuzzy_match_app(query: str, apps: Dict[str, Path]) -> Optional[Tuple[str, Path]]:
    q = (query or "").strip().lower()
    if not q or not apps:
        return None
    if q in apps:
        return q, apps[q]
    substr = [k for k in apps if q in k]
    if substr:
        best = min(substr, key=len)
        return best, apps[best]
    matches = difflib.get_close_matches(q, list(apps.keys()), n=1, cutoff=0.55)
    if matches:
        return matches[0], apps[matches[0]]
    return None


class ProductivityMixin:
    """Mixed into OriginIsland for M3 features (#15, #16, #17, #27, #28)."""

    def _init_productivity(self) -> None:
        self.clipboard_history = ClipboardHistory(maxlen=20)
        self.screenshot_watcher = ScreenshotWatcher()
        self._start_menu_apps: Optional[Dict[str, Path]] = None

    def route_quick_command(self, raw_text: str) -> Tuple[str, str]:
        """Route command bar input -> (kind, result_message)."""
        text = (raw_text or "").strip()
        if not text:
            return "empty", ""

        if text.startswith(">"):
            return "jarvis", text[1:].strip()

        # Math expression
        math_val = safe_eval_math(text)
        if math_val is not None:
            formatted = str(int(math_val)) if math_val == int(math_val) else str(math_val)
            return "math", f"= {formatted}"

        # Named timer (e.g. "tea 3m") — only short phrases, so sentences go to JARVIS
        low = text.lower()
        if low.startswith("timer "):
            text = text[6:].strip()
        if hasattr(self, "start_named_timer") and len(text.split()) <= 4:
            t = self.start_named_timer(text)
            if t is not None:
                return "timer", f"Timer '{t.label}' started"

        # App launch via Start Menu .lnk: "open spotify" (fuzzy) or an exact app name
        app_query = None
        for prefix in ("open ", "launch ", "start ", "run "):
            if low.startswith(prefix):
                app_query = text[len(prefix):].strip()
                break
        if self._start_menu_apps is None:
            self._start_menu_apps = index_start_menu_apps()
        if app_query is not None:
            hit = fuzzy_match_app(app_query, self._start_menu_apps)
        else:
            hit = (low, self._start_menu_apps[low]) if low in self._start_menu_apps else None
        if hit is not None:
            name, path = hit
            try:
                os.startfile(str(path))
                return "app", f"Opening {name}"
            except OSError:
                pass

        return "jarvis", text

    # ── #16 Screenshot card / #17 clipboard history hooks ───────────────────

    def _poll_screenshot_card(self) -> None:
        try:
            new_shot = self.screenshot_watcher.poll()
        except Exception:
            new_shot = None
        if new_shot is None:
            return
        self._latest_screenshot = new_shot
        if hasattr(self, "show_notification"):
            self.show_notification("Screenshot", "Screenshot saved", new_shot.name, url=new_shot.as_uri())

    def record_clipboard_text(self, text: str) -> None:
        """Feed the 20-item, password-filtered clipboard history (#17)."""
        try:
            self.clipboard_history.add(text)
        except Exception:
            pass

    def run_quick_command(self, raw_text: str) -> bool:
        """Handle command-bar input locally. Returns True if handled (not sent to JARVIS)."""
        text = (raw_text or "").strip()
        if not text:
            return True
        # "pizza 25m" with a delivery keyword -> ETA activity
        low = text.lower()
        if hasattr(self, "add_manual_delivery") and any(k in low for k in ("pizza", "food", "order", "delivery", "uber", "ride", "cab")):
            if self.add_manual_delivery(text) is not None:
                self._quick_command_feedback(f"Tracking '{text}'")
                return True
        kind, msg = self.route_quick_command(text)
        if kind == "jarvis":
            return False
        self._quick_command_feedback(msg)
        return True

    def _quick_command_feedback(self, msg: str) -> None:
        if hasattr(self, "_assistant_reply"):
            self._assistant_status = "Ready"
            self._assistant_reply = msg
            self._assistant_typewriter_idx = 0
        if hasattr(self, "_wake_timer"):
            self._wake_timer()
        self.update()
