"""Low-latency bass / mid / high band levels for the audio capture thread.

The capture thread reads short hops (default 256 samples, ~5 ms at 48 kHz)
instead of whole 1024-sample blocks, and asks a ``BandAnalyzer`` for the raw
level of each band after every hop. Two modes:

* ``"iir"`` (default when SciPy is installed): Butterworth band filters run on
  the stream, and each band's level is the peak of the rectified output over
  roughly one cycle of the band's lowest frequency. A rise shows up within the
  hop it happens in; the cycle-long peak window only slows the fall, which the
  release envelope smooths anyway, and keeps steady bass tones from rippling.
* ``"fft"``: the original analysis (mean FFT magnitude over a Hann-windowed
  1024-sample window), but recomputed every hop on a sliding window.

Both give amplitude-like values. The capture thread normalizes them by a
running peak, so only ratios matter and the two modes can be swapped live.

``per_ref_step`` keeps the envelope knobs (Attack, Decay, ...), which were
tuned as "per 1024-sample block at 48 kHz", meaning the same thing at any hop.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

try:  # SciPy is optional: without it the FFT mode is used.
    from scipy.signal import butter as _butter
    from scipy.signal import sosfilt as _sosfilt

    SCIPY_AVAILABLE = True
except Exception:  # noqa: BLE001 - any import failure means "no IIR mode"
    _butter = None
    _sosfilt = None
    SCIPY_AVAILABLE = False

# The envelope knobs were tuned for one step per 1024 samples at 48 kHz.
REF_STEP_SEC = 1024.0 / 48000.0

BAND_MODES = ("iir", "fft")
DEFAULT_HOP = 256
MIN_HOP = 64
MAX_HOP = 1024
# Longest peak window for IIR bands (25 Hz bass -> 40 ms).
MAX_PEAK_WINDOW_SEC = 0.04


def per_ref_step(rate: float, dt: float, ref_dt: float = REF_STEP_SEC) -> float:
    """Convert a per-reference-step smoothing rate (0..1) to one for ``dt``.

    ``x += (target - x) * r`` applied once per ``ref_dt`` equals applying the
    returned rate once per ``dt``: both have the same time constant.
    """
    r = min(1.0, max(0.0, float(rate)))
    if r >= 1.0:
        return 1.0
    if dt <= 0.0:
        return 0.0
    return 1.0 - (1.0 - r) ** (dt / ref_dt)


def per_ref_factor(factor: float, dt: float, ref_dt: float = REF_STEP_SEC) -> float:
    """Convert a per-reference-step multiplier (e.g. a 0.992 peak fall) to ``dt``."""
    f = min(1.0, max(0.0, float(factor)))
    if dt <= 0.0:
        return 1.0
    return f ** (dt / ref_dt)


def attack_time_ms(rate: float, ref_dt: float = REF_STEP_SEC) -> float:
    """Time constant of an Attack setting in ms (0 for an instant attack)."""
    r = min(1.0, max(0.0, float(rate)))
    if r >= 1.0:
        return 0.0
    if r <= 0.0:
        return math.inf
    return -ref_dt * 1000.0 / math.log(1.0 - r)


def normalize_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    if mode == "auto" or mode not in BAND_MODES:
        mode = "iir"
    if mode == "iir" and not SCIPY_AVAILABLE:
        return "fft"
    return mode


def normalize_hop(value: Any, block_size: int) -> int:
    try:
        hop = int(float(value))
    except (TypeError, ValueError):
        hop = DEFAULT_HOP
    hop = max(MIN_HOP, min(MAX_HOP, hop))
    return min(hop, max(MIN_HOP, int(block_size)))


class BandAnalyzer:
    """Raw bass / mid / high levels plus window RMS, updated per hop."""

    def __init__(
        self,
        rate: float,
        block_size: int,
        bands: tuple[tuple[float, float], tuple[float, float], tuple[float, float]],
        mode: str = "iir",
    ) -> None:
        self.rate = float(rate)
        self.block_size = int(block_size)
        self.mode = normalize_mode(mode)
        self.window = np.hanning(self.block_size)
        self.freqs = np.fft.rfftfreq(self.block_size, d=1.0 / self.rate)
        # Last ``block_size`` mono samples, oldest first (gate RMS, FFT mode).
        self.history = np.zeros(self.block_size, dtype=np.float64)
        self.set_bands(bands)

    def set_bands(
        self,
        bands: tuple[tuple[float, float], tuple[float, float], tuple[float, float]],
    ) -> None:
        nyq = self.rate / 2.0
        self.bands = tuple((float(lo), float(hi)) for lo, hi in bands)
        bass, mid, high = self.bands
        self.masks = (
            (self.freqs >= bass[0]) & (self.freqs <= bass[1]),
            (self.freqs > mid[0]) & (self.freqs <= mid[1]),
            (self.freqs > high[0]) & (self.freqs <= high[1]),
        )
        self.sos: list[Any] = []
        self.zi: list[Any] = []
        self.rect: list[np.ndarray] = []
        if self.mode != "iir":
            return
        for lo, hi in self.bands:
            lo_n = min(max(lo, 1.0) / nyq, 0.98)
            hi_n = min(max(hi, lo + 1.0) / nyq, 0.99)
            if hi_n <= lo_n:
                hi_n = min(0.99, lo_n * 1.5)
            sos = _butter(2, [lo_n, hi_n], btype="bandpass", output="sos")
            self.sos.append(sos)
            self.zi.append(np.zeros((sos.shape[0], 2)))
            win = int(round(self.rate * min(MAX_PEAK_WINDOW_SEC, 1.0 / max(lo, 1.0))))
            self.rect.append(np.zeros(max(1, win), dtype=np.float64))

    def reset(self) -> None:
        self.history[:] = 0.0
        for zi in self.zi:
            zi[:] = 0.0
        for buf in self.rect:
            buf[:] = 0.0

    def process(self, mono: np.ndarray) -> tuple[float, float, float, float]:
        """Feed one hop of mono samples; returns (bass, mid, high, window RMS)."""
        x = np.asarray(mono, dtype=np.float64).reshape(-1)
        n = x.size
        if n >= self.block_size:
            self.history[:] = x[-self.block_size:]
        elif n:
            self.history[:-n] = self.history[n:]
            self.history[-n:] = x
        rms = float(np.sqrt(np.mean(self.history ** 2)))
        if self.mode == "iir":
            levels = []
            for i, sos in enumerate(self.sos):
                y, self.zi[i] = _sosfilt(sos, x, zi=self.zi[i])
                buf = self.rect[i]
                y = np.abs(y)
                if y.size >= buf.size:
                    buf[:] = y[-buf.size:]
                else:
                    buf[:-y.size] = buf[y.size:]
                    buf[-y.size:] = y
                levels.append(float(buf.max()))
            return levels[0], levels[1], levels[2], rms
        spec = np.abs(np.fft.rfft(self.history * self.window))
        bass_m, mid_m, high_m = self.masks
        return (
            float(np.mean(spec[bass_m])) if bass_m.any() else 0.0,
            float(np.mean(spec[mid_m])) if mid_m.any() else 0.0,
            float(np.mean(spec[high_m])) if high_m.any() else 0.0,
            rms,
        )


class DelayLine:
    """Delays published audio values by a fixed time (Light delay knob).

    Loopback capture hears audio before it leaves the speakers, so a fast
    pipeline can light up ahead of the sound people hear. ``push`` stores the
    live values; ``pop`` returns the newest values at least ``delay`` old.
    """

    def __init__(self) -> None:
        self._items: list[tuple[float, Any]] = []
        self._current: Any = None

    def push(self, now: float, value: Any, delay: float) -> Any:
        if delay <= 0.0:
            self._items.clear()
            self._current = value
            return value
        self._items.append((now, value))
        cutoff = now - delay
        i = 0
        while i < len(self._items) and self._items[i][0] <= cutoff:
            self._current = self._items[i][1]
            i += 1
        if i:
            del self._items[:i]
        # Bound memory if the clock jumps; 2 s of 5 ms hops is plenty.
        if len(self._items) > 1000:
            del self._items[: len(self._items) - 1000]
        return self._current
