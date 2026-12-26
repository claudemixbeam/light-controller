"""Timeline: shows made of clips on tracks, played against a clock.

A clip plays a saved Look or Chaser from ``start_ms`` for ``length_ms`` with
its own fade in and out. Clips on one track never overlap; across tracks the
top track (first in the list) wins, like layers in an image editor. A track
can be hidden (``enabled`` off: its clips do not play), locked (the UI does
not edit it) and mixed down with ``level``.

Shows live in ``config/timelines.json``:

    {"current": "Show 1",
     "shows": [{"name": "Show 1", "length_ms": 60000, "loop": false, "bpm": 120,
                "tracks": [{"id": "t1", "name": "Track 1", "enabled": true,
                            "locked": false, "level": 1.0,
                            "clips": [{"id": "c1", "kind": "look", "ref": "Warm",
                                       "start_ms": 0, "length_ms": 8000,
                                       "fade_in_ms": 500, "fade_out_ms": 0,
                                       "colour": "#ffd00b"}]}]}]}

Everything is worked out from the playhead position alone, so the same spot
always gives the same light, played, paused or scrubbed. A chaser that follows
the music beat therefore runs at the show's BPM here; one with a fixed BPM
keeps its own.

Modes: "edit" and "blind" allow editing; "blind" moves the playhead but sends
nothing to the lights; "live" sends to the lights and refuses edits.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from operator import itemgetter
import re
import zlib
from typing import Any

import chasers
import looks

MAX_SHOWS = 50
MAX_TRACKS = 32
MAX_CLIPS = 1000  # in one show
MIN_CLIP_MS = 100
MIN_LENGTH_MS = 1000
MAX_LENGTH_MS = 4 * 3600 * 1000
DEFAULT_LENGTH_MS = 60_000
DEFAULT_TRACKS = 6
KINDS = ("look", "chaser")
MODES = ("edit", "blind", "live")
DEFAULT_COLOUR = "#ffd00b"

# How a channel follows a clip's fade (``channel_kinds`` in app.py).
LEVEL = "level"  # brightness: always fades
SOFT = "soft"  # pan/tilt, colour behind a dimmer: glides only over something
SNAP = "snap"  # shutter, wheels, lamp: never at a value between two settings

_ID = re.compile(r"[A-Za-z0-9_-]{1,24}\Z")
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}\Z")


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return int(max(low, min(high, round(number))))


def clamp_level(value: Any, default: float = 1.0) -> float:
    try:
        level = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(level):
        return default
    return round(max(0.0, min(1.0, level)), 3)


def _unique_id(value: Any, seen: set[str], prefix: str) -> str:
    text = str(value or "")
    if not _ID.match(text) or text in seen:
        n = len(seen) + 1
        while f"{prefix}{n}" in seen:
            n += 1
        text = f"{prefix}{n}"
    seen.add(text)
    return text


def _curves(raw: Any) -> dict[str, list[list[int]]]:
    """Absolute DMX channels, with positions in hundredths of clip percent."""
    curves = {}
    if isinstance(raw, dict):
        for key, points in list(raw.items())[:32]:
            channel = _int(key, 0, 0, looks.MAX_CHANNEL + 1)
            if not 1 <= channel <= looks.MAX_CHANNEL or not isinstance(points, list):
                continue
            valid = {}
            for point in points[:64]:
                if isinstance(point, list) and len(point) in (2, 4):
                    x = _int(point[0], -1, 0, 10000)
                    y = _int(point[1], -1, 0, 255)
                    if x >= 0 and y >= 0:
                        valid[x] = [x, y, *(_int(v, y, 0, 255) for v in point[2:])]
            if valid:
                curves[str(channel)] = [valid[x] for x in sorted(valid)]
    return curves


def _sample(points: list[list[int]], x: float) -> int:
    i = bisect_right(points, x, key=itemgetter(0))
    if not i or i == len(points):
        return points[0 if not i else -1][1]
    a, v = points[i - 1][:2]
    b, w = points[i][:2]
    t = (x - a) / (b - a)
    if len(points[i - 1]) == 4:
        # Cubic Bézier with control times at one and two thirds.
        c, d = points[i - 1][2:]
        u = 1 - t
        return round(u**3*v + 3*u*u*t*c + 3*u*t*t*d + t**3*w)
    return round(v + (w - v) * t)


def normalize_clip(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        return None
    ref = looks.clean_name(raw.get("ref"))
    if not ref:
        return None
    length = _int(raw.get("length_ms"), 0, 0, MAX_LENGTH_MS)
    if length < MIN_CLIP_MS:
        return None
    fade_in = _int(raw.get("fade_in_ms"), 0, 0, length)
    colour = str(raw.get("colour") or "")
    curves = _curves(raw.get("curves"))
    label = looks.clean_name(raw.get("label"))
    phase = {}
    if raw["kind"] == "chaser":
        offset = _int(raw.get("offset_ms"), 0, 0, MAX_LENGTH_MS)
        if offset:
            phase["offset_ms"] = offset
            seed_id = str(raw.get("seed_id") or "")
            if _ID.match(seed_id):
                phase["seed_id"] = seed_id
    return {
        **phase,
        **({"label": label} if label else {}),
        **({"curves": curves} if curves else {}),
        **({"group": raw["group"]} if isinstance(raw.get("group"), str) and _ID.fullmatch(raw["group"]) else {}),
        "id": str(raw.get("id") or ""),
        "kind": raw["kind"],
        "ref": ref,
        "start_ms": _int(raw.get("start_ms"), 0, 0, MAX_LENGTH_MS),
        "length_ms": length,
        "fade_in_ms": fade_in,
        "fade_out_ms": _int(raw.get("fade_out_ms"), 0, 0, length - fade_in),
        "colour": colour.lower() if _COLOUR.match(colour) else DEFAULT_COLOUR,
    }


def _without_overlaps(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """In time order; a clip starting inside the one before it starts after it."""
    out: list[dict[str, Any]] = []
    for clip in sorted(clips, key=lambda c: c["start_ms"]):
        end = out[-1]["start_ms"] + out[-1]["length_ms"] if out else 0
        if clip["start_ms"] < end:
            length = clip["start_ms"] + clip["length_ms"] - end
            if length < MIN_CLIP_MS:
                continue
            fade_in = min(clip["fade_in_ms"], length)
            clip = {
                **clip, "start_ms": end, "length_ms": length, "fade_in_ms": fade_in,
                "fade_out_ms": min(clip["fade_out_ms"], length - fade_in),
            }
        out.append(clip)
    return out


def _items(raw, key, limit=128):
    items = raw.get(key)
    return [x for x in items[:limit] if isinstance(x, dict)] if isinstance(items, list) else []


def _program(raw):
    markers = [{"name": looks.clean_name(m.get("name")), "ms": _int(m.get("ms"), 0, 0, MAX_LENGTH_MS)}
               for m in _items(raw, "markers") if looks.clean_name(m.get("name"))]
    groups, palettes = [], []
    for group in _items(raw, "groups", 32):
        ids = group.get("ids")
        name = looks.clean_name(group.get("name"))
        if name and isinstance(ids, list):
            groups.append({"name": name, "ids": [str(i)[:80] for i in ids[:512]]})
    for item in _items(raw, "palettes", 64):
        name = looks.clean_name(item.get("name"))
        channels = looks.normalize_channels(item.get("channels"))
        if name and channels:
            palettes.append({"name": name, "channels": channels})
    cues = []
    for c in _items(raw, "cues"):
        ref = looks.clean_name(c.get("ref"))
        if not ref:
            continue
        cue = {"ref": ref, "palette": looks.clean_name(c.get("palette"))}
        # Missing values retain the Look's fade and manual GO respectively.
        for key, ceiling in (("fade_ms", looks.MAX_FADE_MS), ("follow_ms", 3600000)):
            if type(c.get(key)) is int and c[key] >= 0:
                cue[key] = min(ceiling, c[key])
        cues.append(cue)
    return {"markers": sorted(markers, key=lambda m: m["ms"]), "groups": groups,
            "palettes": palettes, "cues": cues}


def references(show, kind, name):
    refs = [c["ref"] for t in show["tracks"] for c in t["clips"] if c["kind"] == kind]
    if kind == "look":
        refs.extend(c["ref"] for c in show.get("cues", []))
    return any(r.lower() == name.lower() for r in refs)


def normalize_show(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = looks.clean_name(raw.get("name"))
    if not name:
        return None
    tracks: list[dict[str, Any]] = []
    track_ids: set[str] = set()
    clip_ids: set[str] = set()
    room = MAX_CLIPS
    raw_tracks = raw.get("tracks") if isinstance(raw.get("tracks"), list) else []
    for item in raw_tracks[:MAX_TRACKS]:
        if not isinstance(item, dict):
            continue
        raw_clips = item.get("clips") if isinstance(item.get("clips"), list) else []
        clips = _without_overlaps([c for c in map(normalize_clip, raw_clips[:room]) if c])
        room -= len(clips)
        for clip in clips:
            clip["id"] = _unique_id(clip["id"], clip_ids, "c")
        tracks.append({
            "id": _unique_id(item.get("id"), track_ids, "t"),
            "name": looks.clean_name(item.get("name")) or f"Track {len(tracks) + 1}",
            "enabled": item.get("enabled") is not False,
            "locked": item.get("locked") is True,
            "level": clamp_level(item.get("level")),
            "clips": clips,
        })
    return {
        "name": name,
        "length_ms": _int(raw.get("length_ms"), DEFAULT_LENGTH_MS, MIN_LENGTH_MS, MAX_LENGTH_MS),
        "loop": raw.get("loop") is True,
        "bpm": chasers.clamp_bpm(raw.get("bpm")),
        "tracks": tracks,
        **_program(raw),
    }


def new_show(name: str) -> dict[str, Any]:
    show = normalize_show({"name": name, "tracks": [{} for _ in range(DEFAULT_TRACKS)]})
    assert show is not None
    return show


def normalize_file(raw: Any) -> tuple[list[dict[str, Any]], str]:
    """(shows, name of the open one). There is always at least one show."""
    raw = raw if isinstance(raw, dict) else {}
    shows: list[dict[str, Any]] = []
    for item in raw.get("shows") if isinstance(raw.get("shows"), list) else []:
        show = normalize_show(item)
        if show is not None and find(shows, show["name"]) is None and len(shows) < MAX_SHOWS:
            shows.append(show)
    if not shows:
        shows.append(new_show("Show 1"))
    current = find(shows, raw.get("current")) or shows[0]
    return shows, current["name"]


def find(shows: list[dict[str, Any]], name: Any) -> dict[str, Any] | None:
    wanted = looks.clean_name(name).lower()
    return next((show for show in shows if show["name"].lower() == wanted), None)


def rename_ref(shows: list[dict[str, Any]], kind: str, old: str, new: str) -> bool:
    """A Look or Chaser got a new name: its clips follow. True if any did."""
    changed = False
    for show in shows:
        if kind == "look":
            for cue in show.get("cues", []):
                if cue["ref"].lower() == old.lower():
                    cue["ref"] = new
                    changed = True
        for track in show["tracks"]:
            for clip in track["clips"]:
                if clip["kind"] == kind and clip["ref"].lower() == old.lower():
                    clip["ref"] = new
                    changed = True
    return changed


# ---------------------------------------------------------------------------
# Playback
# ---------------------------------------------------------------------------

def envelope(clip: dict[str, Any], pos_ms: float) -> float | None:
    """0-1 fade of a clip at a playhead position, None outside the clip."""
    t = pos_ms - clip["start_ms"]
    if not 0 <= t < clip["length_ms"]:
        return None
    level = 1.0
    if clip["fade_in_ms"] > 0:
        level = min(level, t / clip["fade_in_ms"])
    if clip["fade_out_ms"] > 0:
        level = min(level, (clip["length_ms"] - t) / clip["fade_out_ms"])
    return level


def step_seconds(chaser: dict[str, Any], show_bpm: float) -> float:
    bpm = show_bpm if chaser.get("sync") == "music" else chaser.get("bpm", chasers.DEFAULT_BPM)
    return chaser.get("beats", 1.0) * 60.0 / bpm


class TimelinePlayer:
    """The playhead, and the channel values under it."""

    def __init__(self) -> None:
        self.state = "stopped"  # stopped / paused / playing
        self.mode = "edit"
        self.lit: set[int] = set()  # channels written last frame
        self._pos = 0.0  # ms, at _anchor while playing
        self._anchor = 0.0
        self._player = chasers.ChaserPlayer()

    def outputting(self) -> bool:
        """True while the timeline drives lights."""
        return self.state != "stopped" and self.mode != "blind"

    def position(self, now: float) -> float:
        if self.state != "playing":
            return self._pos
        return self._pos + max(0.0, now - self._anchor) * 1000.0

    def play(self, now: float, length_ms: int) -> None:
        if self.state == "playing":
            return
        if self._pos >= length_ms:
            self._pos = 0.0
        self._anchor = now
        self.state = "playing"

    def pause(self, now: float) -> None:
        if self.state == "playing":
            self._pos = self.position(now)
            self.state = "paused"

    def halt(self, now: float) -> None:
        """Lights go back to the show; the playhead stays where it is."""
        self._pos = self.position(now)
        self.state = "stopped"

    def stop(self, now: float) -> None:
        """The Stop button: halt, and rewind when already stopped."""
        if self.state == "stopped":
            self._pos = 0.0
        self.halt(now)

    def seek(self, pos_ms: float, now: float, length_ms: int) -> None:
        self._pos = max(0.0, min(float(length_ms), pos_ms))
        self._anchor = now

    def memory(self, now: float) -> dict[str, Any]:
        """What a restarted engine needs to carry on (see resume)."""
        return {"state": self.state, "mode": self.mode, "pos_ms": round(self.position(now))}

    def resume(self, kept: dict[str, Any], now: float, away_sec: float, show: dict[str, Any]) -> None:
        """Carry on as if the show had played while the engine was away."""
        state, mode = kept["state"], kept["mode"]
        if state not in ("stopped", "paused", "playing") or mode not in MODES:
            return
        pos, length = max(0.0, float(kept["pos_ms"])), show["length_ms"]
        if state == "playing":
            pos += away_sec * 1000.0
            if pos >= length:
                if show["loop"]:
                    pos = math.fmod(pos, length)
                else:
                    state, pos = "stopped", 0.0
        self.state, self.mode = state, mode
        self.seek(pos, now, length)

    def advance(self, now: float, show: dict[str, Any]) -> float:
        """Playhead for this frame; loops or stops at the end marker."""
        pos = self.position(now)
        length = show["length_ms"]
        if self.state == "playing" and pos >= length:
            if show["loop"]:
                pos = math.fmod(pos, length)
                self._pos, self._anchor = pos, now
            else:
                self.state = "stopped"
                pos = self._pos = 0.0
        return pos

    def frame(
        self,
        now: float,
        show: dict[str, Any],
        all_looks: list[dict[str, Any]],
        all_chasers: list[dict[str, Any]],
        below: dict[int, int],
        kinds: dict[int, str],
        wave_map: Any = None,
    ) -> dict[int, int]:
        """Channel values this frame, laid over ``below`` (the show frame)."""
        pos = self.advance(now, show)
        if not self.outputting():
            return {}
        out: dict[int, int] = {}
        for track in reversed(show["tracks"]):  # the top track goes on last
            if not track["enabled"] or track["level"] <= 0:
                continue
            # Normalization sorts clips and removes overlaps. Only the last
            # start at or before the playhead can be active, even after a seek.
            clips = track["clips"]
            index = bisect_right(clips, pos, key=itemgetter("start_ms")) - 1
            if index < 0:
                continue
            clip = clips[index]
            level = envelope(clip, pos)
            if level is not None:
                values = self._clip_values(clip, pos, show, all_looks, all_chasers, wave_map)
                if clip.get("curves"):
                    values = values.copy()
                    x = (pos - clip["start_ms"]) * 10000 / clip["length_ms"]
                    for key, points in clip["curves"].items():
                        ch = int(key)
                        if ch in values and kinds.get(ch) in (LEVEL, SOFT):
                            values[ch] = _sample(points, x)
                mix(out, below, values, level * track["level"], kinds)
        return out

    def _clip_values(
        self, clip: dict[str, Any], pos: float, show: dict[str, Any],
        all_looks: list[dict[str, Any]], all_chasers: list[dict[str, Any]], wave_map: Any,
    ) -> dict[int, int]:
        if clip["kind"] == "look":
            look = looks.find(all_looks, clip["ref"])
            return look["channels"] if look else {}
        chaser = chasers.find(all_chasers, clip["ref"])
        if chaser is None or not chaser["steps"]:
            return {}
        step = step_seconds(chaser, show["bpm"])
        return self._player.at(
            chaser,
            (pos - clip["start_ms"] + clip.get("offset_ms", 0)) / 1000.0 / step,
            step,
            # A random chaser plays the same order every time it is run.
            seed=zlib.crc32(clip.get("seed_id", clip["id"]).encode()) % 1_000_000 + 1,
            wave_map=wave_map(chaser) if wave_map else None,
        )

    def status(self, now: float) -> dict[str, Any]:
        return {"state": self.state, "mode": self.mode, "pos_ms": int(self.position(now))}


def mix(
    out: dict[int, int], below: dict[int, int], values: dict[int, int],
    level: float, kinds: dict[int, str],
) -> None:
    """Lay ``values`` over ``out`` (else ``below``) at a fade level of 0-1."""
    for ch, value in values.items():
        kind = kinds.get(ch, LEVEL)
        base = out.get(ch, below.get(ch))
        if level >= 1.0 or kind == SNAP or (kind == SOFT and base is None):
            out[ch] = value
        else:
            base = base or 0
            out[ch] = int(round(base + (value - base) * level))
