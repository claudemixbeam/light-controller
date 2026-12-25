"""The running show, kept so a restarted engine carries on with it.

``run.py`` names a file in the temp folder (``LC_SHOW_STATE``) and removes it
when the app closes, so a crash or an engine restart brings the show back
while the next start of the app is a fresh one. ``python app.py`` on its own
has no such file and keeps nothing.

Not kept: Auto DJ and the Nodes switch (armed by hand), and unsaved edits.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import chasers
import looks
import production
import timeline

PATH_ENV = "LC_SHOW_STATE"
VERSION = 1
# A chaser's position moves all the time; saving it this often is enough.
POSITION_EVERY_SEC = 1.0
# This many restores in a minute: what is playing may be what crashes the
# engine, so only levels and blackout come back.
CRASH_WINDOW_SEC = 60.0
CRASH_LIMIT = 3
# Slider settings of the Audio tab (they reach config.json only on Save).
SLIDERS = (
    "audio_mode", "beat_sensitivity", "attack_rate", "decay", "beat_decay", "peak_hold_ms",
    "decay_curve", "noise_gate", "light_delay_ms", "min_brightness", "max_brightness",
    "kick_boost", "beat_wave", "beat_wave_ms", "beam_spread",
)


def capture(state: Any, now: float) -> dict[str, Any]:
    """Everything to bring back, as plain JSON data."""
    return {
        "blackout": state.audio_paused_by_blackout,
        "audio": state.audio_enabled or state.audio_resume_pending,
        "master": state.master,
        "white": sorted(state.white_universes),
        "desk": sorted([u, ch, value] for (u, ch), value in state.manual_channels.items()),
        "sliders": {name: getattr(state, name) for name in SLIDERS},
        "bands": {name: list(getattr(state, name)) for name in ("bass_hz", "mid_hz", "high_hz")},
        "limits": state.output_limits.settings,
        "tap": state.tap.bpm if state.tap.active else None,
        "aim": state.aim.snapshot(),
        "look": state.look_player.memory(now),
        "chaser": state.chaser_player.memory(),
        "timeline": {"show": state.timeline_name, **state.timeline_player.memory(now)},
        # Only to turn them off again: a search does not go on by itself.
        "finder": state.finder.lit_channels(),
    }


def _same(value: Any, like: Any) -> bool:
    if isinstance(like, str):
        return isinstance(value, str)
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _steady(data: dict[str, Any]) -> str:
    """The data without the positions that move by themselves."""
    moving = {"look": ("left_ms",), "chaser": ("pos",), "timeline": ("pos_ms",)}
    fixed = {
        key: {k: v for k, v in value.items() if k not in moving.get(key, ())} if isinstance(value, dict) else value
        for key, value in data.items()
    }
    return json.dumps(fixed, sort_keys=True)


def apply(state: Any, data: dict[str, Any], now: float, away_sec: float, replay: bool,
          wave_map: Callable[[dict[str, Any]], dict[int, float]] | None = None) -> list[str]:
    """Bring a show back. Each part on its own, so a bad one costs only itself."""
    done: list[str] = []

    def audio() -> None:
        dark = data["blackout"] is True
        state.set_audio_enabled(data["audio"] is True and not dark, blackout=dark)
        if dark:
            done.append("blackout")

    def master() -> None:
        if _same(data["master"], 1.0):
            state.master = max(0.0, min(1.0, float(data["master"])))

    def white() -> None:
        state.white_universes = {int(u) for u in data["white"]}
        if state.white_universes:
            done.append("All White")

    def sliders() -> None:
        for name, value in data["sliders"].items():
            if name in SLIDERS and _same(value, getattr(state, name)):
                setattr(state, name, value)

    def bands() -> None:
        state.set_bands(data["bands"])

    def limits() -> None:
        state.output_limits = production.OutputLimits(data["limits"], state.fixtures)

    def desk() -> None:
        # All or nothing: half a set of faders is a wrong picture.
        rows = [(int(u), int(ch), int(value)) for u, ch, value in data["desk"]]
        for universe, channel, value in rows:
            state.set_manual_channel((universe - 1) * 512 + channel, value)

    def tap() -> None:
        if data["tap"]:
            state.tap.set_bpm(float(data["tap"]), now)

    def aiming() -> None:
        kept = data["aim"]
        if kept["mode"] != "off":
            state.aim.set(kept["mode"], kept["u"], kept["v"])

    def look() -> None:
        if data["look"]:
            manual = {(u - 1) * 512 + ch: value for (u, ch), value in state.manual_channels.items()}
            state.look_player.resume(data["look"], manual, now)
            done.append(f"Look {state.look_player.name}")

    def chaser() -> None:
        kept = data["chaser"]
        entry = chasers.find(state.chasers, kept["name"]) if kept else None
        if entry and entry["steps"]:
            state.chaser_player.resume(entry, kept, now)
            if wave_map:
                state.chaser_player.wave_map = wave_map(entry)
            done.append(f"Chaser {entry['name']}")

    def show() -> None:
        kept = data["timeline"]
        entry = timeline.find(state.timelines, state.timeline_name) or state.timelines[0]
        if kept["show"] == entry["name"]:
            state.timeline_player.resume(kept, now, away_sec, entry)
            if state.timeline_player.state == "playing":
                done.append(f"Timeline {entry['name']}")

    def finder() -> None:
        state.finder.darken(data.get("finder", []), now)

    parts = [finder, audio, master, white, sliders, bands, limits, desk, tap]
    if replay:
        parts += [aiming, look, chaser, show]
    for part in parts:
        try:
            part()
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            print(f"[Show] Could not restore {part.__name__} ({type(exc).__name__}: {exc})")
    return done


class Memory:
    """Reads and writes the state file. ``picture`` runs on the event loop;
    ``write`` may run on any thread."""

    def __init__(self, path: Path | str | None, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path else None
        self.clock = clock
        self._lock = threading.Lock()
        self._taken = 0
        self._written = 0
        self._last = ""
        self._last_at = -math.inf
        self._restores: list[float] = []

    def picture(self, state: Any, now: float) -> tuple[int, str] | None:
        """The state to write, or None when nothing changed."""
        if self.path is None:
            return None
        data = capture(state, now)
        steady = _steady(data)
        moving = data["chaser"] is not None or bool(data["look"] and data["look"]["fading"])
        if steady == self._last and not (moving and now - self._last_at >= POSITION_EVERY_SEC):
            return None
        self._last, self._last_at = steady, now
        self._taken += 1
        return self._taken, json.dumps({"v": VERSION, "at": self.clock(), "restores": self._restores, **data})

    def write(self, number: int, text: str) -> None:
        with self._lock:
            if self.path is None or number <= self._written:
                return
            # No fsync: this is for a crash of the engine, not of the computer.
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, self.path)
            self._written = number

    def failed(self, exc: OSError) -> None:
        """The next picture is written even if nothing changes until then."""
        self._last = ""
        print(f"[Show] Could not keep the show state ({exc})")

    def save(self, state: Any, now: float) -> bool:
        """Write now, on this thread (Blackout: before it is confirmed)."""
        picture = self.picture(state, now)
        if picture is None:
            return False
        try:
            self.write(*picture)
        except OSError as exc:
            self.failed(exc)
            return False
        return True

    def restore(self, state: Any, now: float,
                wave_map: Callable[[dict[str, Any]], dict[int, float]] | None = None) -> str:
        """Bring back what the last engine left; returns what, for the page."""
        if self.path is None:
            return ""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return ""
        except (OSError, ValueError, RecursionError) as exc:
            print(f"[Show] State file not usable ({exc})")
            return ""
        if not isinstance(data, dict) or data.get("v") != VERSION:
            return ""
        wall = self.clock()
        kept = data.get("restores")
        recent = [t for t in kept if _same(t, 0.0) and 0 <= wall - t < CRASH_WINDOW_SEC] if isinstance(kept, list) else []
        self._restores = [*recent, wall]
        replay = len(self._restores) < CRASH_LIMIT
        at = data.get("at")
        away = max(0.0, min(3600.0, wall - at)) if _same(at, 0.0) else 0.0
        done = apply(state, data, now, away, replay, wave_map)
        if not replay:
            done.append("levels only, because the engine keeps stopping")
        # Count this restore now: the engine may not live until the next save.
        self.save(state, now)
        return ", ".join(done) or "levels"
