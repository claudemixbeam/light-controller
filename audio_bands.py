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

import importlib.util
import math
from typing import Any

import numpy as np

# Listing a capability in the dashboard must not load the entire signal stack.
try:
    SCIPY_AVAILABLE = importlib.util.find_spec("scipy") is not None
except (ImportError, ValueError):
    SCIPY_AVAILABLE = False
_butter = _sosfilt = None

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


def prepare_mode(value: Any) -> str:
    """Resolve optional filters on the capture thread, before opening the recorder."""
    global _butter, _sosfilt, SCIPY_AVAILABLE
    mode = normalize_mode(value)
    if mode == "iir" and _butter is None:
        try:
            from scipy.signal import butter, sosfilt
        except Exception:  # Broken native dependencies also fall back to FFT.
            SCIPY_AVAILABLE = False
            return "fft"
        _sosfilt = sosfilt
        _butter = butter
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
        self.mode = prepare_mode(mode)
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


# Kick vs snare. Onsets are found on the Bass band (fast), but that band
# (often 25-150 Hz, gentle filter) also rises with a snare's body and any 808
# layer under it. A snare or clap "cracks" at 2-8 kHz; a kick does not, and
# its sub bass (steep low-pass at 100 Hz) peaks above a snare's.
KICK_SUB_HZ = 100.0
KICK_NOISE_HZ = (2000.0, 8000.0)
# Peak windows: about one cycle of the sub band, a few ms for the crack.
_KICK_SUB_WINDOW_SEC = 0.02
_KICK_NOISE_WINDOW_SEC = 0.004
# A kick onset must rise at least this much (dB) over the bass level ~20 ms
# before (a new 808 note over a sounding one rises only a few dB).
KICK_MIN_RISE_DB = 6.0
# A hit "cracks" (snare, clap) when the 2-8 kHz band jumps at least this
# much (dB; a held cymbal does not)...
CRACK_RISE_DB = 6.0
# ...to at least this share of the bass level at the same moment. Measured
# at onsets: kicks (with hats) 0.02-0.3, snares 0.6-1.6.
CRACK_RATIO = 0.45
# A cracking hit still counts as a kick when its sub bass reaches this share
# of recent kicks' (kick + clap on 2 and 4). The snare's own low end (an 808
# layer, its body) stays well under the kick's.
KICK_LIKE_SUB = 0.85
# Clean hits teach the kick level only if their sub rose at least this much.
KICK_TEACH_RISE_DB = 15.0
# How long after the onset a cracking hit's sub bass is measured.
KICK_CONFIRM_SEC = 0.03


class KickDetector:
    """Tells kicks from snares and claps at the onsets the caller finds.

    Feed every hop to ``process``. At an onset, ``onset`` answers "kick" at
    once when the hit has no crack (most kicks: no added delay), or
    "pending" when it cracks; ``poll`` then answers "kick" or "snare" once
    ``KICK_CONFIRM_SEC`` has passed, from how strong the hit's sub bass got
    compared with recent clean kicks (which ``process`` keeps learning).
    """

    def __init__(self, rate: float, block_size: int = 1024, mode: str = "iir") -> None:
        self.rate = float(rate)
        self.mode = prepare_mode(mode)
        self.block_size = int(block_size)
        nyq = self.rate / 2.0
        self.history = np.zeros(self.block_size, dtype=np.float64)
        self.window = np.hanning(self.block_size)
        freqs = np.fft.rfftfreq(self.block_size, d=1.0 / self.rate)
        self.masks = (
            (freqs >= 20.0) & (freqs <= KICK_SUB_HZ),
            (freqs >= KICK_NOISE_HZ[0]) & (freqs <= KICK_NOISE_HZ[1]),
        )
        self.sos: list[Any] = []
        self.zi: list[Any] = []
        self.rect: list[np.ndarray] = []
        if self.mode == "iir":
            # 4th order: about 24 dB/octave, so a snare's ~200 Hz body is
            # ~24 dB down. Low-pass only: a high-pass would add delay.
            filters = (
                (_butter(4, KICK_SUB_HZ / nyq, btype="lowpass", output="sos"), _KICK_SUB_WINDOW_SEC),
                (
                    _butter(
                        4,
                        [KICK_NOISE_HZ[0] / nyq, min(KICK_NOISE_HZ[1] / nyq, 0.99)],
                        btype="bandpass",
                        output="sos",
                    ),
                    _KICK_NOISE_WINDOW_SEC,
                ),
            )
            for sos, win in filters:
                self.sos.append(sos)
                self.zi.append(np.zeros((sos.shape[0], 2)))
                self.rect.append(np.zeros(max(1, int(round(self.rate * win)))))
        # Recent (sub, noise) levels, newest last, one per hop.
        self.levels: list[tuple[float, float]] = []
        # Sub peaks of the last clean kicks (see kick_sub).
        self._kick_peaks: list[float] = []
        # Open measurement after an onset:
        # [hops left, sub peak so far, cracked, sub level before the onset].
        self._window: list[Any] | None = None
        self._verdict: str | None = None
        self._last_hop = 256

    def reset(self) -> None:
        self.history[:] = 0.0
        for zi in self.zi:
            zi[:] = 0.0
        for buf in self.rect:
            buf[:] = 0.0
        self.levels.clear()
        self._window = None

    def process(self, mono: np.ndarray) -> float:
        """Feed one hop; returns the sub-bass level."""
        x = np.asarray(mono, dtype=np.float64).reshape(-1)
        n = x.size
        if n:
            self._last_hop = n
        if self.mode == "iir":
            out = []
            for i, sos in enumerate(self.sos):
                y, self.zi[i] = _sosfilt(sos, x, zi=self.zi[i])
                buf = self.rect[i]
                y = np.abs(y)
                if y.size >= buf.size:
                    buf[:] = y[-buf.size:]
                else:
                    buf[:-y.size] = buf[y.size:]
                    buf[-y.size:] = y
                out.append(float(buf.max()))
            sub, noise = out
        else:
            if n >= self.block_size:
                self.history[:] = x[-self.block_size:]
            elif n:
                self.history[:-n] = self.history[n:]
                self.history[-n:] = x
            spec = np.abs(np.fft.rfft(self.history * self.window))
            sub, noise = (float(np.mean(spec[m])) if m.any() else 0.0 for m in self.masks)
        self.levels.append((sub, noise))
        if len(self.levels) > 64:
            del self.levels[:-64]
        self._verdict = None
        if self._window is not None:
            self._window[0] -= 1
            self._window[1] = max(self._window[1], sub)
            if self._window[0] <= 0:
                _left, peak, cracked, sub_before = self._window
                self._window = None
                if not cracked:
                    # Only clean hits whose sub rose like a kick teach the
                    # kick level (a new 808 note over a sounding one rises
                    # less).
                    rise = 20.0 * math.log10((peak + 1e-9) / (sub_before + 1e-9))
                    if rise >= KICK_TEACH_RISE_DB:
                        self._learn(peak)
                elif self.kick_sub is None or peak >= KICK_LIKE_SUB * self.kick_sub:
                    self._verdict = "kick"
                else:
                    self._verdict = "snare"
        return sub

    @property
    def kick_sub(self) -> float | None:
        """Upper-quartile sub peak of the last clean kicks (None until two).

        Upper, not median: a run of softer kicks must not pull the level
        down to where a snare's 808 layer passes for a kick."""
        if len(self._kick_peaks) < 2:
            return None
        ordered = sorted(self._kick_peaks)
        return ordered[min(len(ordered) - 1, (3 * len(ordered)) // 4)]

    def _learn(self, peak: float) -> None:
        self._kick_peaks.append(peak)
        if len(self._kick_peaks) > 8:
            del self._kick_peaks[0]

    def _before(self, steps_back: int, band: int) -> float:
        """Lowest level of a band (0 sub, 1 crack) in the few hops around
        ``steps_back`` hops ago, i.e. just before the hit started."""
        lo = max(0, len(self.levels) - 2 - steps_back)
        hi = max(1, len(self.levels) - steps_back + 1)
        return min(lv[band] for lv in self.levels[lo:hi])

    def onset(self, steps_back: int, bass: float) -> str:
        """Classify an onset the caller just found: "kick" or "pending".

        ``steps_back`` is how many hops back "before the hit" is (about
        20 ms); ``bass`` the caller's Bass level now, which the crack is
        compared with.
        """
        if not self.levels:
            return "kick"
        sub, noise = self.levels[-1]
        crack_rise = 20.0 * math.log10((noise + 1e-9) / (self._before(steps_back, 1) + 1e-9))
        cracked = (
            crack_rise >= CRACK_RISE_DB
            and noise >= CRACK_RATIO * bass
            and self.kick_sub is not None  # until clean kicks are known, trust onsets
        )
        hops = max(1, int(math.ceil(KICK_CONFIRM_SEC * self.rate / self._last_hop)))
        self._window = [hops, sub, cracked, self._before(steps_back, 0)]
        return "pending" if cracked else "kick"

    def poll(self) -> str | None:
        """"kick" or "snare" once a pending onset's window has closed (else None)."""
        verdict = self._verdict
        self._verdict = None
        return verdict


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
