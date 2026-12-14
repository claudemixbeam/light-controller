"""Pure EQ spectrum math: log-spaced FFT bins for the Audio-tab analyzer.

No I/O and no imports from ``app``.  ``compute_spectrum_bins`` is
deterministic, so it can be tested without an audio device.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

DEFAULT_CONFIG: dict[str, Any] = {
    "bins": 96,
    "tilt_db_per_oct": 3.0,
    "floor_db": -90.0,
    "average_ms": 80.0,
}

MIN_HZ = 20.0
MAX_HZ = 20000.0
WINDOW_SAMPLES = 4096
# Peak-envelope kernel: how far (in display points) a partial can reach and
# how fast it falls off with distance.
PEAK_REACH_POINTS = 2.0
PEAK_SLOPE_DB_PER_POINT = 6.0


def _finite(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def normalize_config(raw: Any) -> dict[str, Any]:
    """Return a complete, clamped ``audio.spectrum`` section."""
    source = raw if isinstance(raw, dict) else {}
    bins = int(round(_finite(source.get("bins"), 96.0)))
    return {
        "bins": max(32, min(160, bins)),
        "tilt_db_per_oct": _clamp(_finite(source.get("tilt_db_per_oct"), 3.0), -6.0, 12.0),
        "floor_db": _clamp(_finite(source.get("floor_db"), -90.0), -120.0, -20.0),
        "average_ms": _clamp(_finite(source.get("average_ms"), 80.0), 0.0, 1000.0),
    }


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    """Snapshot-friendly config plus the fixed axis bounds."""
    return {
        "bins": int(config.get("bins", 96)),
        "min_hz": MIN_HZ,
        "max_hz": MAX_HZ,
        "floor_db": float(config.get("floor_db", -90.0)),
    }


class _Layout:
    """Precomputed FFT-bin ranges for one (size, rate, bins, range) combo."""

    def __init__(self, size: int, rate: float, n_bins: int, min_hz: float, top_hz: float) -> None:
        self.key = (size, rate, n_bins, min_hz, top_hz)
        self.freqs = np.fft.rfftfreq(size, d=1.0 / rate)
        self.window = np.hanning(size)
        edges = np.geomspace(min_hz, top_hz, n_bins + 1)
        self.centres = np.sqrt(edges[:-1] * edges[1:])
        # Each display point is a peak envelope over its neighbourhood: the
        # strongest FFT bin within two points either side, minus a penalty
        # that grows with log-distance from the point's centre. A partial
        # then shows as a clean peak that slopes into its neighbours, rather
        # than alternating with the empty gap next to it (aliasing at ~96
        # points). Same idea as an analyzer drawing the per-pixel maximum of
        # a finer FFT, with a sloped kernel so peaks do not turn into steps.
        step_oct = math.log2(top_hz / min_hz) / n_bins
        reach = PEAK_REACH_POINTS * step_oct
        log_freqs = np.log2(np.maximum(self.freqs, 1e-9))
        idx_parts: list[np.ndarray] = []
        pen_parts: list[np.ndarray] = []
        starts: list[int] = []
        self.wide = np.zeros(n_bins, dtype=bool)
        total = 0
        for i, centre in enumerate(np.log2(self.centres)):
            left = int(np.searchsorted(log_freqs, centre - reach, side="left"))
            right = int(np.searchsorted(log_freqs, centre + reach, side="right"))
            left = max(left, 1)  # skip DC
            if right <= left:
                continue
            idx = np.arange(left, right)
            self.wide[i] = True
            starts.append(total)
            idx_parts.append(idx)
            pen_parts.append(np.abs(log_freqs[idx] - centre) / step_oct * PEAK_SLOPE_DB_PER_POINT)
            total += idx.size
        self.flat_idx = np.concatenate(idx_parts) if idx_parts else np.zeros(0, dtype=int)
        self.flat_pen = np.concatenate(pen_parts) if pen_parts else np.zeros(0)
        self.starts = np.asarray(starts, dtype=int)
        self.tilt_octaves = np.log2(np.maximum(self.freqs, 1.0) / 1000.0)


def _layout_for(cache: dict[str, Any], size: int, rate: float, n_bins: int, min_hz: float, top_hz: float) -> _Layout:
    key = (size, rate, n_bins, min_hz, top_hz)
    layout = cache.get("layout")
    if layout is None or layout.key != key:
        layout = _Layout(size, rate, n_bins, min_hz, top_hz)
        cache["layout"] = layout
    return layout


def _prepare(samples_mono: Any, sample_rate: float, n_bins: int, min_hz: float, max_hz: float):
    n_bins = max(1, int(n_bins))
    min_hz = _finite(min_hz, MIN_HZ)
    max_hz = _finite(max_hz, MAX_HZ)
    rate = _finite(sample_rate, 0.0)
    if rate <= 0.0 or min_hz <= 0.0 or max_hz <= min_hz:
        return None
    if samples_mono is None:
        return None
    samples = np.asarray(samples_mono, dtype=np.float64).reshape(-1)
    samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
    if samples.size < 2:
        return None
    # Never ask for frequencies above what this sample rate can represent.
    top_hz = min(max_hz, 0.98 * (rate * 0.5))
    if top_hz <= min_hz:
        return None
    return samples, rate, n_bins, min_hz, top_hz


def _power(samples: np.ndarray, layout: _Layout) -> np.ndarray:
    magnitude = np.abs(np.fft.rfft(samples * layout.window))
    # A full-scale sine on a Hann window peaks at N/4.
    magnitude /= max(1e-12, samples.size / 4.0)
    return magnitude * magnitude


def _levels(power: np.ndarray, layout: _Layout, floor_db: float, tilt: float) -> list[int]:
    db = 10.0 * np.log10(np.maximum(power, 1e-24)) + tilt * layout.tilt_octaves
    values = np.interp(layout.centres, layout.freqs, db)
    if layout.starts.size:
        peaks = np.maximum.reduceat(db[layout.flat_idx] - layout.flat_pen, layout.starts)
        # Deep bass points narrower than one FFT bin keep the interpolated
        # curve when it is higher than any sloped neighbour.
        values[layout.wide] = np.maximum(peaks, values[layout.wide])
    values = np.nan_to_num(values, nan=floor_db, posinf=0.0, neginf=floor_db)
    scaled = np.rint((values - floor_db) / -floor_db * 255.0)
    return [int(v) for v in np.clip(scaled, 0, 255)]


def _floor(floor_db: Any) -> float:
    value = _finite(floor_db, -90.0)
    # The 0..255 mapping needs a negative floor; keep it sane.
    return -1e-6 if value >= 0.0 else value


def compute_spectrum_bins(
    samples_mono: Any,
    sample_rate: float,
    n_bins: int = 96,
    min_hz: float = MIN_HZ,
    max_hz: float = MAX_HZ,
    floor_db: float = -90.0,
    tilt_db_per_oct: float = 3.0,
) -> list[int]:
    """Return ``n_bins`` log-spaced levels, 0 = ``floor_db`` and 255 = 0 dBFS.

    Stateless single-frame version. Each point is a sloped peak envelope of
    the FFT bins around it; deep bass points between FFT bins interpolate the
    dB curve. ``SpectrumAnalyzer`` adds averaging.
    """
    prepared = _prepare(samples_mono, sample_rate, n_bins, min_hz, max_hz)
    if prepared is None:
        return [0] * max(1, int(n_bins))
    samples, rate, n_bins, min_hz, top_hz = prepared
    layout = _layout_for({}, samples.size, rate, n_bins, min_hz, top_hz)
    return _levels(_power(samples, layout), layout, _floor(floor_db), _finite(tilt_db_per_oct, 3.0))


class SpectrumAnalyzer:
    """Spectrum with per-FFT-bin power averaging across frames.

    Like the Web Audio AnalyserNode's ``smoothingTimeConstant``, power is
    averaged over time *before* dB conversion and banding. A single FFT frame
    of music scatters by several dB per bin; averaging ~80 ms of overlapping
    frames removes that flicker at the cost of one multiply-add per bin.
    """

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}
        self._avg: np.ndarray | None = None
        self._key: tuple | None = None

    def reset(self) -> None:
        self._avg = None

    def process(
        self,
        samples_mono: Any,
        sample_rate: float,
        dt: float,
        n_bins: int = 96,
        floor_db: float = -90.0,
        tilt_db_per_oct: float = 3.0,
        average_ms: float = 80.0,
        min_hz: float = MIN_HZ,
        max_hz: float = MAX_HZ,
    ) -> list[int]:
        prepared = _prepare(samples_mono, sample_rate, n_bins, min_hz, max_hz)
        if prepared is None:
            self.reset()
            return [0] * max(1, int(n_bins))
        samples, rate, n_bins, min_hz, top_hz = prepared
        layout = _layout_for(self._cache, samples.size, rate, n_bins, min_hz, top_hz)
        power = _power(samples, layout)
        tau = max(0.0, _finite(average_ms, 80.0)) / 1000.0
        step = _finite(dt, 0.0)
        if self._avg is None or self._key != layout.key or tau <= 0.0 or step <= 0.0:
            self._avg = power
        else:
            self._avg += (power - self._avg) * (1.0 - math.exp(-step / tau))
        self._key = layout.key
        return _levels(self._avg, layout, _floor(floor_db), _finite(tilt_db_per_oct, 3.0))
