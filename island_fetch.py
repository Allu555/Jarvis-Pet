"""
F3: Shared Background Fetch & TTL Cache Helper for Origin Island.

Runs blocking network/IO tasks on Qt's QThreadPool so the Island UI thread
never stalls, with a built-in TTL cache per key.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _FetchSignals(QObject):
    done = Signal(str, object)
    error = Signal(str, str)


class _FetchTask(QRunnable):
    def __init__(self, key: str, fn: Callable[[], Any], signals: _FetchSignals) -> None:
        super().__init__()
        self._key = key
        self._fn = fn
        self._signals = signals

    def run(self) -> None:
        try:
            res = self._fn()
            self._signals.done.emit(self._key, res)
        except Exception as exc:
            self._signals.error.emit(self._key, str(exc))


class FetchManager:
    """Thread-pooled background fetcher with per-key TTL cache."""

    def __init__(self, pool: Optional[QThreadPool] = None) -> None:
        self._pool = pool
        self._lock = threading.Lock()
        self._cache: Dict[str, Tuple[float, Any]] = {}  # key -> (expires_at, value)
        self._inflight: set[str] = set()
        # Keep each task's signal object alive until its result is delivered on
        # the UI thread; otherwise Python frees it when the runnable finishes and
        # the queued done/error signal is silently dropped.
        self._live_signals: set = set()

    def get_cached(self, key: str, now: Optional[float] = None) -> Optional[Any]:
        t = time.monotonic() if now is None else now
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            exp, val = entry
            if t >= exp:
                del self._cache[key]
                return None
            return val

    def set_cached(self, key: str, value: Any, ttl_seconds: float, now: Optional[float] = None) -> None:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._cache[key] = (t + max(0.0, ttl_seconds), value)

    def invalidate(self, key: Optional[str] = None) -> None:
        with self._lock:
            if key is None:
                self._cache.clear()
            else:
                self._cache.pop(key, None)

    def fetch_async(
        self,
        key: str,
        fn: Callable[[], Any],
        ttl_seconds: float = 60.0,
        on_done: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        force: bool = False,
    ) -> Optional[Any]:
        """Return cached value immediately if valid; otherwise run ``fn`` in background."""
        if not force:
            cached = self.get_cached(key)
            if cached is not None:
                if on_done is not None:
                    on_done(cached)
                return cached

        with self._lock:
            if key in self._inflight:
                return None
            self._inflight.add(key)

        signals = _FetchSignals()

        def _handle_done(k: str, val: Any) -> None:
            self.set_cached(k, val, ttl_seconds)
            with self._lock:
                self._inflight.discard(k)
                self._live_signals.discard(signals)
            if on_done is not None:
                on_done(val)

        def _handle_err(k: str, msg: str) -> None:
            with self._lock:
                self._inflight.discard(k)
                self._live_signals.discard(signals)
            if on_error is not None:
                on_error(msg)

        with self._lock:
            self._live_signals.add(signals)
        signals.done.connect(_handle_done)
        signals.error.connect(_handle_err)

        pool = self._pool or QThreadPool.globalInstance()
        pool.start(_FetchTask(key, fn, signals))
        return None


_shared_fetch: Optional[FetchManager] = None


def shared_fetch() -> FetchManager:
    global _shared_fetch
    if _shared_fetch is None:
        _shared_fetch = FetchManager()
    return _shared_fetch
