"""
Beat detection for dancing pets.

``BeatDetector`` is pure logic: feed it audio peak levels (0..1) with
timestamps and it reports onsets (a peak clearly above the recent average) and
a smoothed "energy" level. ``shared_beat()`` samples the system output meter
(Windows Core Audio, via the island's AudioMeterService) at most every 25 ms,
so any number of pets can ask for the beat without extra audio calls.
"""

from __future__ import annotations

import time
from typing import Callable, Optional, Tuple

MIN_LEVEL = 0.06          # quieter than this is silence
ONSET_RATIO = 1.35        # peak must beat the running average by this much
MIN_GAP = 0.22            # seconds between beats (≈ 270 BPM ceiling)
AVG_RATE = 4.0            # running-average follow speed (per second)
MIN_RISE = 0.05           # a beat is a jump from the previous frame, not a plateau


class BeatDetector:
    def __init__(self):
        self.avg = 0.0
        self.energy = 0.0
        self.last_beat = -10.0
        self.prev = 0.0
        self._last_t: Optional[float] = None

    def feed(self, level: float, now: float) -> bool:
        """Returns True when ``level`` at ``now`` is a beat onset."""
        level = max(0.0, min(1.0, float(level)))
        dt = 0.0 if self._last_t is None else max(0.0, min(0.5, now - self._last_t))
        self._last_t = now
        k = min(1.0, dt * AVG_RATE)
        is_beat = (level > MIN_LEVEL and level > self.avg * ONSET_RATIO
                   and level - self.prev >= MIN_RISE
                   and now - self.last_beat >= MIN_GAP)
        self.prev = level
        self.avg += (level - self.avg) * k
        self.energy += (level - self.energy) * min(1.0, dt * 6.0)
        if is_beat:
            self.last_beat = now
        return is_beat

    def pulse(self, now: float, decay: float = 0.18) -> float:
        """1.0 right on a beat, easing to 0 over ``decay`` seconds."""
        t = now - self.last_beat
        if t < 0 or t > decay:
            return 0.0
        x = 1.0 - t / decay
        return x * x


def _system_peak() -> float:
    try:
        from origin_island import AudioMeterService
        return float(AudioMeterService.get_peaks()[0])
    except Exception:
        return 0.0


class _SharedBeat:
    def __init__(self, sampler: Callable[[], float] = _system_peak,
                 clock: Callable[[], float] = time.monotonic):
        self._sampler = sampler
        self._clock = clock
        self.detector = BeatDetector()
        self._last_sample = -1.0

    def poll(self) -> Tuple[float, float]:
        """(beat pulse 0..1, energy 0..1), sampling the meter at most every 25 ms."""
        now = self._clock()
        if now - self._last_sample >= 0.025:
            self._last_sample = now
            self.detector.feed(self._sampler(), now)
        return self.detector.pulse(now), self.detector.energy


_shared: Optional[_SharedBeat] = None


def shared_beat() -> _SharedBeat:
    global _shared
    if _shared is None:
        _shared = _SharedBeat()
    return _shared
