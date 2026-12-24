"""Offline show inspection, patch planning and controller output limits."""
import json
import math
import os
import sys

import auto_dj
import chasers
import fixture_profiles as profiles
import looks
import timeline
import show_validation


def patch_plan(fixtures, reserved=(), compact=False):
    """Keep the first valid assignment. Pack only conflicts unless explicitly compacting."""
    used = set(reserved)
    pending = []
    for i, fx in enumerate(fixtures):
        base = profiles.base_channel(fx)
        width = profiles.width(fx["mode"])
        span = range(base, base + width)
        if compact or fx["start_addr"] + width > 513 or used.intersection(span):
            pending.append((i, width))
        else:
            used.update(span)
    changes = []
    for i, width in sorted(pending, key=lambda item: -item[1]):
        fx = fixtures[i]
        u = fx["universe"]
        offset = (u - 1) * 512
        for addr in range(1, 514 - width):
            span = range(offset + addr, offset + addr + width)
            if not used.intersection(span):
                used.update(span)
                if addr != fx["start_addr"]:
                    changes.append({"index": i, "id": fx["id"], "label": fx["label"],
                                    "universe": u, "old": fx["start_addr"], "new": addr, "width": width})
                break
        else:
            raise ValueError(f"No free span of {width} channels on universe {u}. No changes made.")
    return changes


def limits(raw):
    defaults = {"enabled": False, "brightness": 100, "rise_ms": 0, "lock_shutter": False,
                "pan_min": 0, "pan_max": 255, "tilt_min": 0, "tilt_max": 255}
    if not isinstance(raw, dict):
        raise ValueError("Invalid limits.")
    for key, default in defaults.items():
        value = raw.get(key, default)
        maximum = {"brightness": 100, "rise_ms": 3000}.get(key, 255)
        if type(value) is not type(default) or not 0 <= value <= maximum:
            raise ValueError(f"Invalid {key}.")
        defaults[key] = value
    for axis in ("pan", "tilt"):
        if defaults[axis+"_min"] > defaults[axis+"_max"]:
            raise ValueError("Minimum travel must be below maximum.")
    zone = raw.get("zone")
    if zone is not None:
        if (not isinstance(zone, list) or len(zone) != 4 or
                any(type(n) is not int or not 0 <= n <= 255 for n in zone) or
                zone[0] > zone[1] or zone[2] > zone[3]):
            raise ValueError("Invalid pan / tilt exclusion zone.")
        defaults["zone"] = zone
    return defaults


class OutputLimits:
    def __init__(self, settings, fixtures):
        self.settings = limits(settings)
        self.levels = set()
        self.bounds = {}
        self.axes = []
        self.shutters = {}
        self.rises = {}
        for fx in fixtures:
            p = profiles.get(fx.get("mode"))
            base = profiles.base_channel(fx)
            roles = ["dimmer"] if "dimmer" in p.roles else ["r", "g", "b", "w"]
            self.levels.update(base+p.roles[k] for k in roles if k in p.roles)
            for axis in ("pan", "tilt"):
                if axis in p.roles:
                    self.bounds[base+p.roles[axis]] = (self.settings[axis+"_min"], self.settings[axis+"_max"])
            if "pan" in p.roles and "tilt" in p.roles:
                self.axes.append((base+p.roles["pan"], base+p.roles["tilt"], profiles.motion_channels(fx)))
            for offset, default in p.defaults:
                name = p.channel_names[offset].lower() if offset < len(p.channel_names) else ""
                if "shutter" in name or "strobe" in name:
                    self.shutters[base+offset] = default

    def exclude(self, updates, previous):
        """Omit a move when its swept DMX rectangle intersects the blocked area."""
        zone = self.settings.get("zone")
        if not self.settings["enabled"] or not zone:
            return updates
        target = dict(updates)
        skip = set()
        for pan, tilt, channels in self.axes:
            if not any(ch in target for ch in channels):
                continue
            if pan not in previous or tilt not in previous:
                skip.update(channels)
                continue
            def intersects(ch, low, high):
                a, b = self.bounds[ch]
                start = previous[ch]
                end = max(a, min(b, target[ch])) if ch in target else start
                return min(start, end) <= high and max(start, end) >= low
            if intersects(pan, *zone[:2]) and intersects(tilt, *zone[2:]):
                skip.update(channels)
        return [(ch, target[ch]) for ch in target if ch not in skip]

    def apply(self, ch, value, now, previous):
        cfg = self.settings
        if not cfg["enabled"]:
            return value
        if ch in self.levels:
            value = min(value, round(255 * cfg["brightness"] / 100))
            # Interpose a minimum interval between substantial new rises.
            # Falls and blackouts are immediate. Repeated frames never reset the timer.
            if cfg["rise_ms"]:
                low, peak, until, rising = self.rises.get(ch, (previous, previous, -math.inf, False))
                if rising and peak - value >= 32:
                    low, rising = value, False
                if not rising and value - low >= 32:
                    if now < until:
                        value = min(previous, value)
                    else:
                        until = now + cfg["rise_ms"] / 1000
                        peak, rising = value, True
                self.rises[ch] = (min(low, value), max(peak, value), until, rising)
        if ch in self.bounds:
            a, b = self.bounds[ch]
            value = max(a, min(b, value))
        if cfg["lock_shutter"] and ch in self.shutters and value:
            value = self.shutters[ch]
        return value


def rehearsal_frame(show, library, sequences, kinds, wave, pos):
    """Resolve a scratch transport entirely apart from the live player."""
    player = timeline.TimelinePlayer()
    player.play(0, show["length_ms"])
    player.pause(0)
    player.seek(pos, 0, show["length_ms"])
    values = player.frame(0, show, library, sequences, {}, kinds, wave)
    return values


def inspect_show(show, library, sequences, levels):
    issues = []
    intervals = []
    sources = {}
    for track in show["tracks"]:
        if not track["enabled"] or not track["level"]:
            continue
        for clip in track["clips"]:
            key = clip["kind"], clip["ref"]
            if key not in sources:
                if clip["kind"] == "look":
                    item = looks.find(library, clip["ref"])
                    steps = [item] if item else []
                else:
                    item = chasers.find(sequences, clip["ref"])
                    steps = item["steps"] if item else []
                channels = set()
                dark = False
                for step in steps:
                    values = step["channels"]
                    channels.update(values)
                    if levels.intersection(values) and not any(v for ch, v in values.items() if ch in levels):
                        dark = True
                sources[key] = channels, dark
            channels, dark = sources[key]
            start = clip["start_ms"]
            end = start + clip["length_ms"]
            if end > show["length_ms"]:
                issues.append(f"{key[1]} extends past the end.")
            if not channels:
                issues.append(f"Missing or empty source: {key[1]}")
                continue
            if dark:
                issues.append(f"{key[1]} includes a dark intensity step at or after {start/1000:g}s.")
            intervals.append((start, end, track["name"], channels))
    cursor = 0
    active = []
    for start, end, name, channels in sorted(intervals, key=lambda row: row[0]):
        if start >= show["length_ms"]:
            break
        if start > cursor:
            issues.append(f"No clips from {cursor/1000:g}s to {start/1000:g}s.")
        active = [entry for entry in active if entry[0] > start]
        for _, other, used in active:
            if not used.isdisjoint(channels):
                issues.append(f"{start/1000:g}s · {name} and {other} share channel {min(used & channels)}.")
                break
        active.append((end, name, channels))
        cursor = max(cursor, end)
    if cursor < show["length_ms"]:
        issues.append(f"No clips from {cursor/1000:g}s to the end.")
    return {"issues": issues[:100], "count": len(issues), "clips": len(intervals)}


def compare(samples, cfg, bpm):
    if not isinstance(samples, list) or not 1 <= len(samples) <= 6000:
        raise ValueError("Choose up to ten minutes of audio.")
    if type(bpm) not in (int, float) or not 30 <= bpm <= 240:
        raise ValueError("Choose 30–240 BPM.")
    for row in samples:
        if not isinstance(row, list) or len(row) != 3 or any(type(n) is not int or not 0 <= n <= 255 for n in row):
            raise ValueError("Invalid envelope.")
    period = 60 / bpm
    result = {}
    for name in auto_dj.PERSONALITIES:
        dj = auto_dj.AutoDJ()
        dj.configure({**cfg, "personality": name, "venue":"", "reactions":{}}, set())
        frames = []
        for i, row in enumerate(samples):
            now = i / 10
            bass, mid, high = (n/255 for n in row)
            dj.step(now, bass, mid, high, bool(max(row)), period=period,
                    next_beat=(math.floor(now/period)+1)*period)
            level, pulse, width, speed, colour = dj.style
            frames.append([dj.section, min(dj.limit, round(100*(level+pulse*bass))),
                           round(width*100), *[round(x*255) for x in colour]])
        result[name] = frames
    return result


def versions(root):
    folder = root / "backups"
    return {path.stem[10:]: path for path in sorted(folder.glob("timelines-*.json"), reverse=True)
            if path.stem[10:].isdigit() and not path.is_symlink() and path.is_file()
            and path.stat().st_size <= show_validation.MAX_TRANSFER}


def read_version(root, key):
    path = versions(root).get(str(key))
    if not path:
        raise ValueError("Version no longer available.")
    data = json.loads(path.read_text(encoding="utf-8"))
    show_validation.library("timelines.json", data)
    return data["shows"]


def memory_mb():
    """Current process resident memory when available, without a tracing hook."""
    try:
        if sys.platform == "win32":
            import ctypes
            class Counters(ctypes.Structure):
                _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                            ("peak", ctypes.c_size_t), ("rss", ctypes.c_size_t),
                            ("rest", ctypes.c_size_t * 6)]
            counters = Counters()
            counters.size = ctypes.sizeof(counters)
            if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(counters), counters.size):
                return round(counters.rss/1048576, 1)
        elif sys.platform.startswith("linux"):
            with open("/proc/self/statm", encoding="ascii") as stat:
                return round(int(stat.read().split()[1])*os.sysconf("SC_PAGE_SIZE")/1048576, 1)
    except (OSError, ValueError, AttributeError, IndexError):
        pass
    return None
