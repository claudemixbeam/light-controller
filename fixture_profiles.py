"""Fixture channel profiles: which DMX channel does what for each fixture mode.

Built-in modes (RGB, DRGBW, MOVING) keep their old fixed layouts. DIMMER is
one channel on a dimmer pack (a halogen can or profile): it only gets the
dimmer, and previews warm. Real fixtures come from Avolites-style ``.R20`` personality files in
``config/fixtures/`` (the format KingKong desks use too); each file becomes a
mode named after its ``DEVICE`` line, upper-cased (``BEAMSD``, ``LEDPAR``).

From an R20 file the engine drives:
  dimmer (attr H), red/green/blue (T/U/V), a channel named "White"/"W",
  pan/tilt (E/F) and their fine channels (a second E/F row, 16-bit).
Every other channel (shutter, colour wheel, gobo, lamp, reset, ...) is held
at the file's ON value, so the beam opens (shutter 255) and nothing resets.

Pure helpers plus a small registry; ``load_directory`` is the only I/O and
is called by ``app.py`` at startup.
"""

from __future__ import annotations

import math
import re
import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

ROLES = ("dimmer", "r", "g", "b", "w", "pan", "pan_fine", "tilt", "tilt_fine")


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    width: int
    roles: dict[str, int]  # role -> 0-based channel offset
    defaults: tuple[tuple[int, int], ...] = ()  # (offset, value) held channels
    channel_names: tuple[str, ...] = field(default=())
    source: str = "builtin"
    # Preview colour (0-255 RGB) for a light with no colour channels, e.g. a
    # warm halogen on a dimmer. None previews white (colour-wheel beams).
    tint: tuple[int, int, int] | None = None

    @property
    def moving(self) -> bool:
        return "pan" in self.roles or "tilt" in self.roles

    @property
    def has_color(self) -> bool:
        return any(role in self.roles for role in ("r", "g", "b"))

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "width": self.width,
            "moving": self.moving,
            "color": self.has_color,
            "roles": dict(self.roles),
            "channels": list(self.channel_names),
            "holds": [list(item) for item in self.defaults],
            "source": self.source,
            "tint": list(self.tint) if self.tint else None,
        }


BUILTIN: dict[str, Profile] = {
    "RGB": Profile(
        "RGB", "3ch RGB", 3, {"r": 0, "g": 1, "b": 2},
        channel_names=("Red", "Green", "Blue"),
    ),
    "DRGBW": Profile(
        "DRGBW", "5ch Wash", 5, {"dimmer": 0, "r": 1, "g": 2, "b": 3, "w": 4},
        channel_names=("Dimmer", "Red", "Green", "Blue", "White"),
    ),
    "MOVING": Profile(
        "MOVING", "7ch Moving", 7,
        {"pan": 0, "tilt": 1, "dimmer": 2, "r": 3, "g": 4, "b": 5, "w": 6},
        channel_names=("Pan", "Tilt", "Dimmer", "Red", "Green", "Blue", "White"),
    ),
}

# Generic layouts that go through the profile path (render) like R20 files.
GENERIC: dict[str, Profile] = {
    "DIMMER": Profile(
        "DIMMER", "1ch Dimmer", 1, {"dimmer": 0},
        channel_names=("Dimmer",), source="generic", tint=(255, 176, 96),
    ),
}

_registry: dict[str, Profile] = {**BUILTIN, **GENERIC}


# ---------------------------------------------------------------------------
# R20 parsing
# ---------------------------------------------------------------------------

_ATTR_ROLE = {"H": "dimmer", "T": "r", "U": "g", "V": "b"}


def parse_r20(text: str, source: str = "") -> Profile:
    """Build a Profile from the text of an Avolites ``.R20`` personality."""
    device = ""
    name_parts: list[str] = []
    declared_width = 0
    rows: list[tuple[int, str, str, int]] = []  # offset, attr, name, on
    in_dmx = False

    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        head = line.split()[0].upper()
        if in_dmx:
            if head == "END":
                in_dmx = False
                continue
            try:
                parts = shlex.split(line)
            except ValueError:
                continue
            # bank fader type offset level curve attr checksum "name" on hi lo
            if len(parts) < 10:
                continue
            try:
                offset = int(parts[3])
                on_value = int(parts[9])
            except ValueError:
                continue
            rows.append((offset, parts[6].upper(), parts[8], max(0, min(255, on_value))))
            continue
        if head == "DEVICE":
            bits = line.split()
            if len(bits) > 1:
                device = bits[1]
        elif head == "NAME":
            try:
                name_parts = shlex.split(line)[1:]
            except ValueError:
                name_parts = []
        elif head == "TYPE":
            bits = line.split()
            if len(bits) > 2 and bits[2].isdigit():
                declared_width = int(bits[2])
        elif head == "DMX":
            in_dmx = True

    if not device:
        raise ValueError("R20 file has no DEVICE line")
    if not rows:
        raise ValueError(f"R20 {device}: no DMX channel rows")

    width = max(declared_width, max(offset for offset, *_ in rows))
    names = [""] * width
    roles: dict[str, int] = {}
    defaults: list[tuple[int, int]] = []
    seen_axis: dict[str, int] = {}

    for offset, attr, name, on_value in sorted(rows):
        index = offset - 1
        if not 0 <= index < width:
            continue
        names[index] = name
        lowered = name.strip().lower()
        role = _ATTR_ROLE.get(attr)
        if role is None and lowered in ("white", "w"):
            role = "w"
        if role is None and attr in ("E", "F"):
            axis = "pan" if attr == "E" else "tilt"
            count = seen_axis.get(axis, 0)
            seen_axis[axis] = count + 1
            if count == 0 and "fine" not in lowered and "low" not in lowered:
                role = axis
            elif count <= 1:
                role = f"{axis}_fine"
        if role is not None and role not in roles:
            roles[role] = index
        else:
            defaults.append((index, on_value))

    # NAME "maker" "model": the model alone fits the rig card's mode menu.
    label = (name_parts[-1].strip() if name_parts else "") or device
    key = device.upper()
    return Profile(
        key=key,
        label=f"{width}ch {label}",
        width=width,
        roles=roles,
        defaults=tuple(defaults),
        channel_names=tuple(names),
        source=source or "r20",
    )


def load_directory(folder: Path) -> list[str]:
    """Register every ``*.R20`` profile in ``folder``. Returns warnings."""
    warnings: list[str] = []
    if not folder.is_dir():
        return warnings
    for path in sorted(folder.iterdir()):
        if path.suffix.upper() != ".R20" or not path.is_file():
            continue
        try:
            profile = parse_r20(path.read_text(encoding="latin-1"), source=path.name)
        except (OSError, ValueError) as exc:
            warnings.append(f"{path.name}: {exc}")
            continue
        if profile.key in BUILTIN:
            warnings.append(f"{path.name}: DEVICE {profile.key} clashes with a built-in mode")
            continue
        _registry[profile.key] = profile
    return warnings


# ---------------------------------------------------------------------------
# Types made by Find lights (finder.py), kept in config/light_types.json
# ---------------------------------------------------------------------------

MAX_TYPES = 200


def clean_type_name(raw: Any) -> str:
    """One line of plain text: names end up in menus on every page."""
    text = re.sub(r"[\x00-\x1f\x7f<>&\"'`]", " ", raw) if isinstance(raw, str) else ""
    return " ".join(text.split())[:40].strip()


def _type_from_json(item: Any) -> Profile | None:
    if not isinstance(item, dict):
        return None
    key, label, count = item.get("key"), clean_type_name(item.get("label")), item.get("width")
    roles, holds, names = item.get("roles"), item.get("holds"), item.get("channels")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Z0-9_]{1,48}", key) or not label:
        return None
    if type(count) is not int or not 1 <= count <= 512:
        return None
    if not isinstance(roles, dict) or not roles or not isinstance(holds, list) or not isinstance(names, list):
        return None
    if not set(roles) <= set(ROLES) or ("pan" in roles) != ("tilt" in roles) or len(names) != count:
        return None
    if any(f"{axis}_fine" in roles and axis not in roles for axis in ("pan", "tilt")):
        return None
    if not all(isinstance(h, (list, tuple)) and len(h) == 2 and all(type(v) is int for v in h) for h in holds):
        return None
    if not all(0 <= value <= 255 for _offset, value in holds):
        return None
    offsets = [*roles.values(), *(offset for offset, _value in holds)]
    if not all(type(o) is int and 0 <= o < count for o in offsets) or len(set(offsets)) != len(offsets):
        return None
    return Profile(
        key=key, label=label, width=count, roles=dict(roles),
        defaults=tuple((offset, value) for offset, value in holds),
        channel_names=tuple(clean_type_name(name) for name in names), source="found",
    )


def normalize_types(raw: Any) -> list[Profile]:
    """The usable types of a light_types.json list; the rest is dropped."""
    out: dict[str, Profile] = {}
    for item in raw if isinstance(raw, list) else []:
        profile = _type_from_json(item)
        if profile is not None and profile.key not in out and len(out) < MAX_TYPES:
            out[profile.key] = profile
    return list(out.values())


def types_to_json(profiles: list[Profile]) -> list[dict[str, Any]]:
    return [
        {
            "key": p.key, "label": p.label, "width": p.width, "roles": dict(p.roles),
            "holds": [list(item) for item in p.defaults], "channels": list(p.channel_names),
        }
        for p in profiles
    ]


def found_types() -> list[Profile]:
    return [p for p in _registry.values() if p.source == "found"]


def register_found(profiles: list[Profile]) -> list[str]:
    """Add saved types; one named like another mode is left out (a warning)."""
    warnings = []
    for profile in profiles:
        if profile.key in _registry and _registry[profile.key].source != "found":
            warnings.append(f"{profile.label}: {profile.key} is already another fixture mode")
        else:
            _registry[profile.key] = profile
    return warnings


def add_found(profile: Profile) -> Profile:
    """Register a new type under a key nothing else uses."""
    if len(found_types()) >= MAX_TYPES:
        raise ValueError(f"At most {MAX_TYPES} light types.")
    base, key, number = profile.key[:40], profile.key[:40], 2
    while key in _registry:
        key, number = f"{base}_{number}", number + 1
    profile = replace(profile, key=key)
    _registry[key] = profile
    return profile


def register(profile: Profile) -> None:
    _registry[profile.key] = profile


def all_profiles() -> list[Profile]:
    return list(_registry.values())


def get(mode: Any) -> Profile:
    """Profile for a fixture mode; unknown modes fall back to DRGBW."""
    return _registry.get(str(mode or "DRGBW").upper(), BUILTIN["DRGBW"])


def is_moving(mode: Any) -> bool:
    return get(mode).moving


def width(mode: Any) -> int:
    return get(mode).width


# ---------------------------------------------------------------------------
# Channel helpers
# ---------------------------------------------------------------------------

def base_channel(fx: dict[str, Any]) -> int:
    return (int(fx.get("universe", 1)) - 1) * 512 + int(fx.get("start_addr", 1))


def role_channel(fx: dict[str, Any], role: str) -> int | None:
    """Global channel of one role (e.g. "pan") for a fixture, or None."""
    offset = get(fx.get("mode")).roles.get(role)
    if offset is None:
        return None
    return base_channel(fx) + offset


def motion_channels(fx: dict[str, Any]) -> list[int]:
    """Pan, tilt and their fine channels (when present)."""
    profile = get(fx.get("mode"))
    base = base_channel(fx)
    return [
        base + profile.roles[role]
        for role in ("pan", "pan_fine", "tilt", "tilt_fine")
        if role in profile.roles
    ]


def _finite01(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return max(0.0, min(1.0, number))


def _byte(value: Any) -> int:
    return int(round(_finite01(value) * 255))


def split16(value: Any) -> tuple[int, int]:
    """0..1 float -> (coarse, fine) bytes of a 16-bit channel pair."""
    word = int(round(_finite01(value) * 65535))
    return word >> 8, word & 0xFF


def render(fx: dict[str, Any], values: Any) -> list[tuple[int, int]]:
    """Channel writes for a profile-driven fixture.

    ``values`` = (dimmer, r, g, b, white, pan, tilt), all 0..1, the same
    tuple nodegraph and the sound look produce.
    """
    profile = get(fx.get("mode"))
    base = base_channel(fx)
    dimmer, r, g, b, white, pan, tilt = values
    roles = profile.roles
    out: list[tuple[int, int]] = [(base + offset, value) for offset, value in profile.defaults]

    def put(role: str, byte: int) -> None:
        if role in roles:
            out.append((base + roles[role], byte))

    put("dimmer", _byte(dimmer))
    put("r", _byte(r))
    put("g", _byte(g))
    put("b", _byte(b))
    put("w", _byte(white))
    for axis, value in (("pan", pan), ("tilt", tilt)):
        if axis not in roles:
            continue
        if f"{axis}_fine" in roles:
            coarse, fine = split16(value)
            put(axis, coarse)
            put(f"{axis}_fine", fine)
        else:
            put(axis, _byte(value))
    out.sort()
    return out
