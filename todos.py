"""
A tiny shared to-do list.

Stored as JSON in ``%APPDATA%\\PixelPet\\todos.json`` so the island card and
JARVIS ("add buy milk to my to-do list") edit the same list. Every read checks
the file's mtime, so a change made by the other process shows up straight away.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

MAX_TEXT = 140


def data_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "PixelPet"


class TodoStore:
    def __init__(self, path: Optional[Path] = None, clock=time.time):
        self.path = Path(path) if path else data_dir() / "todos.json"
        self._clock = clock
        self._items: List[Dict] = []
        self._mtime = None
        self._load()

    # ── persistence ──────────────────────────────────────────────────────────

    def _load(self):
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._items, self._mtime = [], None
            return
        if mtime == self._mtime:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("items", []) if isinstance(data, dict) else []
            self._items = [i for i in items if isinstance(i, dict) and i.get("text")]
        except (OSError, ValueError):
            self._items = []
        self._mtime = mtime

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": self._items}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            self._mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime = None

    # ── queries ──────────────────────────────────────────────────────────────

    def items(self) -> List[Dict]:
        """Open items first (oldest first), then done items (most recent first)."""
        self._load()
        open_ = [i for i in self._items if not i.get("done")]
        done = sorted((i for i in self._items if i.get("done")),
                      key=lambda i: i.get("done_at", 0), reverse=True)
        return open_ + done

    def open_items(self) -> List[Dict]:
        return [i for i in self.items() if not i.get("done")]

    def find(self, query: str) -> Optional[Dict]:
        """Best match for spoken text: exact, then substring, among open items first."""
        q = " ".join(query.lower().split())
        if not q:
            return None
        items = self.items()
        for pred in (lambda t: t == q, lambda t: q in t, lambda t: t in q):
            for i in items:
                if pred(" ".join(i["text"].lower().split())):
                    return i
        return None

    # ── edits ────────────────────────────────────────────────────────────────

    def add(self, text: str) -> Optional[Dict]:
        text = " ".join(str(text).split())[:MAX_TEXT]
        if not text:
            return None
        self._load()
        for i in self._items:
            if not i.get("done") and i["text"].lower() == text.lower():
                return i            # already on the list
        item = {"id": uuid.uuid4().hex[:8], "text": text, "done": False, "created": self._clock()}
        self._items.append(item)
        self._save()
        return item

    def _get(self, item_id: str) -> Optional[Dict]:
        self._load()
        return next((i for i in self._items if i.get("id") == item_id), None)

    def toggle(self, item_id: str) -> Optional[Dict]:
        item = self._get(item_id)
        if item is None:
            return None
        item["done"] = not item.get("done")
        item["done_at"] = self._clock() if item["done"] else None
        self._save()
        return item

    def complete(self, item_id: str) -> Optional[Dict]:
        item = self._get(item_id)
        if item is not None and not item.get("done"):
            return self.toggle(item_id)
        return item

    def remove(self, item_id: str) -> bool:
        item = self._get(item_id)
        if item is None:
            return False
        self._items.remove(item)
        self._save()
        return True

    def clear_done(self) -> int:
        self._load()
        before = len(self._items)
        self._items = [i for i in self._items if not i.get("done")]
        if len(self._items) != before:
            self._save()
        return before - len(self._items)


_store: Optional[TodoStore] = None


def todo_store() -> TodoStore:
    global _store
    if _store is None:
        _store = TodoStore()
    return _store
