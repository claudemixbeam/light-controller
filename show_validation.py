"""Preflight untrusted JSON before changing the patch or replacing show files."""
import json
import math

import channel_copy
import chasers
import fixture_profiles
import looks
import nodegraph
import timeline

MAX_TRANSFER = 32 * 1024 * 1024


def require(condition, field):
    if not condition:
        raise ValueError(f"Invalid {field}")


def tree(value, depth=0):
    require(depth < 40, "nesting depth")
    if isinstance(value, dict):
        for key, item in value.items():
            require(isinstance(key, str) and len(key) <= 256, "field name")
            tree(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            tree(item, depth + 1)
    elif isinstance(value, (float, int)):
        require(abs(value) <= 1e15 and math.isfinite(value), "number")
    elif isinstance(value, str):
        require(len(value) <= 65536, "text length")
        value.encode("utf8")


def config(data):
    require(isinstance(data, dict), "configuration")
    tree(data)
    for key in ("audio", "lighting", "aim", "nodes", "land"):
        if key in data:
            require(isinstance(data[key], dict), key)
    for group in ("fixtures", "trusses"):
        entries = data.get(group, [])
        require(isinstance(entries, list) and len(entries) <= 2048, group)
        seen = set()
        for item in entries:
            require(isinstance(item, dict), group)
            if "id" in item:
                ident = item["id"]
                require(type(ident) in (str, int) and str(ident).strip() and str(ident) not in seen, group + " id")
                seen.add(str(ident))
            for field in ("label", "mode", "focus"):
                if field in item:
                    require(isinstance(item[field], str), field)
            for field in ("x", "y", "depth_m", "rotation_deg"):
                if field in item:
                    require(type(item[field]) in (int, float), field)
            if group == "fixtures":
                u, start = item.get("universe", 1), item.get("start_addr", 1)
                width = fixture_profiles.width(item.get("mode", "DRGBW"))
                require(type(u) is int and 1 <= u <= 4, "fixture universe")
                require(type(start) is int and 1 <= start <= 513-width, "fixture address")
                require(isinstance(item.get("aim", {}), dict), "fixture aim")
    audio = data.get("audio", {})
    for field in ("ml", "bands", "spectrum"):
        require(isinstance(audio.get(field, {}), dict), field)
    for band in audio.get("bands", {}).values():
        require(isinstance(band, list) and len(band) == 2 and
                all(type(v) in (int, float) for v in band) and 0 <= band[0] < band[1], "audio band")
    for key, low, high in (("sample_rate", 8000, 384000), ("block_size", 1, 65536)):
        if key in audio:
            require(type(audio[key]) is int and low <= audio[key] <= high, key)
    lighting = data.get("lighting", {})
    for field in ("color_floor", "moving_head"):
        section = lighting.get(field, {})
        require(isinstance(section, dict) and all(type(v) in (int, float) for v in section.values()), field)
    for section in (data, lighting, audio):
        for key in ("beat_sensitivity", "decay", "beam_spread", "noise_gate", "attack_rate",
                    "min_brightness", "max_brightness", "kick_boost", "beat_decay", "peak_hold_ms"):
            if key in section:
                require(type(section[key]) in (int, float), key)
    if "channel_copies" in data:
        _, error = channel_copy.validate(data["channel_copies"])
        require(not error, "channel copies")


def unchanged(raw, clean, field):
    # A normalizer may add defaults, but never silently drop or clamp imported values.
    if isinstance(raw, dict):
        require(isinstance(clean, dict), field)
        for key, value in raw.items():
            require(key in clean, field + "." + key)
            unchanged(value, clean[key], field + "." + key)
    elif isinstance(raw, list):
        require(isinstance(clean, list) and len(raw) == len(clean), field)
        for a, b in zip(raw, clean):
            unchanged(a, b, field)
    else:
        require(raw == clean and isinstance(raw, bool) == isinstance(clean, bool), field)


def library(name, value):
    tree(value)
    if name == "config.json":
        config(value)
    elif name == "presets.json":
        for label, preset in value.items():
            require(label.strip(), "preset name")
            config(preset)
    elif name == "nodes.json":
        try:
            nodegraph.compile_graph(value)
        except nodegraph.GraphError as exc:
            raise ValueError(f"Invalid node graph: {exc}") from exc
    elif name == "looks.json":
        unchanged(value, looks.to_json(looks.normalize_looks(value)), name)
    elif name == "chasers.json":
        unchanged(value, chasers.to_json(chasers.normalize_chasers(value)), name)
    elif name == "light_types.json":
        types = fixture_profiles.normalize_types(value)
        unchanged(value, fixture_profiles.types_to_json(types), name)
    elif name == "timelines.json":
        require(value.get("shows") and value.get("current"), "timeline selection")
        shows, current = timeline.normalize_file(value)
        canonical = json.loads(json.dumps({"current": current, "shows": shows}))
        unchanged(value, canonical, name)
    else:
        raise ValueError("Unknown show file")
