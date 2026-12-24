"""Smart maker: a light described in words becomes a Look or a Chaser.

"slow blue wave on the back, warm front, beams on the podium" is split into
parts; each part is matched against the words below and against the names of
the rig's own bars. The result is an ordinary Look or Chaser that can be edited
like any other. Everything is local rules: no network, and the same words
always give the same light.

It knows what the rig can do: lights that only make white stay off in a blue
picture, moving heads stay off unless asked for, and a head that cannot reach
a spot is reported instead of pointed somewhere else.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import chasers
import fixture_profiles
import looks

MAX_TEXT = 300
WHITE, WARM, COOL = (255, 255, 255), (255, 170, 90), (190, 215, 255)

COLOURS = {
    "warm white": WARM, "cool white": COOL, "cold white": COOL, "light blue": (90, 170, 255),
    "sky blue": (90, 170, 255), "dark blue": (0, 0, 140), "deep blue": (0, 0, 190), "hot pink": (255, 20, 130),
    "red": (255, 0, 0), "orange": (255, 80, 0), "amber": (255, 130, 0), "gold": (255, 160, 20),
    "yellow": (255, 200, 0), "lime": (150, 255, 0), "green": (0, 255, 0), "turquoise": (0, 255, 170),
    "teal": (0, 180, 150), "cyan": (0, 255, 255), "blue": (0, 0, 255), "indigo": (60, 0, 255),
    "violet": (120, 0, 255), "purple": (150, 0, 255), "lavender": (170, 120, 255), "magenta": (255, 0, 255),
    "pink": (255, 60, 160), "white": WHITE, "warm": WARM, "cool": COOL, "cold": COOL,
}
# Several colours that belong together; a still picture blends them across the rig.
PALETTES = {
    "sunset": ((255, 70, 0), (255, 20, 90), (110, 0, 200)), "sunrise": ((255, 150, 40), (255, 80, 60), (255, 60, 160)),
    "ocean": ((0, 40, 255), (0, 170, 220), (0, 255, 170)), "fire": ((255, 0, 0), (255, 70, 0), (255, 160, 0)),
    "forest": ((0, 160, 20), (120, 255, 0), (0, 200, 90)), "ice": (COOL, (0, 170, 255), WHITE),
    "party": ((255, 0, 120), (0, 90, 255), (255, 160, 0), (0, 255, 120)),
    "club": ((255, 0, 255), (0, 0, 255), (0, 255, 255)), "romantic": ((255, 40, 90), (255, 110, 60)),
    "elegant": (WARM, (255, 130, 0)), "night": ((0, 0, 140), (90, 0, 200)),
    "rainbow": ((255, 0, 0), (255, 160, 0), (0, 255, 0), (0, 255, 255), (0, 0, 255), (255, 0, 255)),
}
SETS = ("party", "club", "sunset", "ocean", "fire", "romantic", "elegant", "night")
PATTERNS = {
    "chase": "chase", "chasing": "chase", "running": "chase", "run": "chase", "fill": "fill", "filling": "fill",
    "build up": "fill", "alternate": "alternate", "alternating": "alternate", "swap": "split", "split": "split",
    "random": "random", "sparkle": "random", "twinkle": "random", "wave": "gradient", "waves": "gradient",
    "flowing": "gradient", "gradient": "gradient", "colour change": "colours", "color change": "colours",
    "changing": "colours", "rotate": "rotate", "rotating": "rotate", "pulse": "pulse", "pulsing": "pulse",
    "breathe": "pulse", "breathing": "pulse", "flash": "flash", "flashing": "flash", "blink": "flash",
    "blinking": "flash", "strobe": "flash",
}
HEAD_PATTERNS = {
    "figure 8": "figure8", "figure eight": "figure8", "circle": "circle", "circles": "circle", "circling": "circle",
    "spiral": "spiral", "pendulum": "pendulum", "swing": "pendulum", "swinging": "pendulum", "sweep": "pendulum",
    "sweeping": "pendulum", "moving": "circle",
}
KINDS = {
    "colour": ("pars", "par", "wash", "washes", "leds", "led", "colour lights", "color lights"),
    "white": ("halogens", "halogen", "dimmers", "dimmer", "fresnels", "fresnel", "white lights"),
    "head": ("moving heads", "moving head", "heads", "head", "beams", "beam", "movers", "mover", "spots"),
}
TARGETS = {
    "podium": "podium", "speaker": "podium", "audience": "audience", "crowd": "audience", "fan": "fan",
    "fanned": "fan", "cross": "cross", "crossed": "cross", "crossing": "cross",
}
DIRECTIONS = (
    (r"left to right|from the left", "ltr"), (r"right to left|from the right", "rtl"),
    (r"(?:centre|center|middle) out|outwards?|from the (?:centre|center|middle)", "out"),
    (r"outside in|inwards?|from the (?:sides|outside)", "in"),
)
LEVELS = {"dark": 0, "off": 0, "no": 0, "without": 0, "dim": 35, "dimmed": 35, "low": 35, "soft": 50, "subtle": 35,
          "medium": 65, "half": 50, "bright": 100, "full": 100}
SPEEDS = {"very slow": -2, "very slowly": -2, "slow": -1, "slowly": -1, "calm": -1, "gentle": -1, "relaxed": -1,
          "very fast": 2, "fast": 1, "quick": 1, "quickly": 1, "energetic": 1}
FADES = {"smooth": 100, "smoothly": 100, "crossfade": 100, "snap": 0, "snappy": 0, "hard": 0, "sharp": 0}
SIDES = {"left": (0.0, 0.4), "right": (0.6, 1.0), "middle": (0.33, 0.67), "centre": (0.33, 0.67), "center": (0.33, 0.67)}
STOP = set("a an the on in at of to and with from for by all lights light lamps bar bars truss make me my please look "
           "looks scene show it then while over across is are be some very every beat beats stage side sides plus".split())
# Beats per step for speed -2..2.
BEATS = {
    "gradient": (2, 1, .5, .25, .25), "pulse": (8, 4, 2, 1, .5), "flash": (2, 1, .5, .5, .5),
    "colours": (16, 8, 4, 2, 1), "head": (2, 1, .5, .25, .25), "": (4, 2, 1, .5, .25),
}
SMOOTH = ("gradient", "pulse")
PATTERN_TEXT = {"gradient": "wave", "colours": "colour change", "random": "random sparkle", "figure8": "figure 8"}

HeadAim = Callable[[dict[str, Any], str, int, int], "tuple[float, float] | None"]


@dataclass
class Part:
    colours: list[tuple[int, int, int]] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    blend: bool = False
    kinds: set[str] = field(default_factory=set)
    bars: list[str] = field(default_factory=list)  # truss ids
    side: str = ""
    level: int | None = None
    pattern: str = ""
    target: str = ""

    @property
    def picks(self) -> bool:
        return bool(self.kinds or self.bars or self.side or self.target or self.pattern in chasers.MOTION_PATTERNS)

    @property
    def empty(self) -> bool:
        return not (self.colours or self.picks or self.pattern or self.level is not None)


@dataclass
class Plan:
    parts: list[Part]
    speed: int | None = None
    fade: int | None = None
    bpm: float | None = None
    beats: float | None = None
    direction: str = "ltr"
    unknown: list[str] = field(default_factory=list)


class _Words:
    """The text of one part; every word is used at most once."""

    def __init__(self, text: str) -> None:
        self.text = f" {text} "

    def take(self, pattern: str) -> re.Match[str] | None:
        found = re.search(rf"(?<![\w])(?:{pattern})(?![\w%])", self.text)
        if found:
            self.text = self.text[:found.start()] + " | " + self.text[found.end():]
        return found

    def take_from(self, table: Any) -> str | None:
        """The first of the table's words in the text (longer phrases first)."""
        words = sorted(table, key=len, reverse=True)
        found = self.take("|".join(map(re.escape, words))) if words else None
        return found.group(0) if found else None

    def take_all(self, table: Any) -> list[str]:
        out = []
        while (word := self.take_from(table)) is not None:
            out.append(word)
        return out


def _bar_words(trusses: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Words for the rig's own bars: their names, and front / back / house."""
    out: dict[str, list[str]] = {}
    for truss in trusses:
        label = " ".join(re.findall(r"\w+", str(truss.get("label") or truss.get("id") or "").lower()))
        out[label] = [str(truss.get("id"))]
        for word in label.split():
            if len(word) > 1 and word not in STOP and not word.isdigit():
                out.setdefault(word, [])
                out[word].append(str(truss.get("id")))
    out.pop("", None)
    by_depth = sorted(trusses, key=lambda t: float(t.get("depth_m") or t.get("y") or 0.0))
    if len(by_depth) > 1:
        out.setdefault("back", [str(by_depth[0].get("id"))])
        out.setdefault("front", [str(by_depth[-1].get("id"))])
    return {word: list(dict.fromkeys(ids)) for word, ids in out.items()}


def _vocabulary(bars: dict[str, list[str]]) -> set[str]:
    words: set[str] = set()
    for table in (COLOURS, PALETTES, PATTERNS, HEAD_PATTERNS, TARGETS, LEVELS, SPEEDS, FADES, SIDES, bars, *KINDS.values()):
        for phrase in table:
            words.update(phrase.split())
    return words


def _correct(text: str, words: set[str]) -> str:
    """Mend small typing errors ("purpel"); short words are left alone."""
    known = words | STOP | {"beat", "beats", "outside", "outwards", "inwards", "percent"}

    def mend(found: re.Match[str]) -> str:
        word = found.group(0)
        if len(word) < 5 or word in known:
            return word
        close = difflib.get_close_matches(word, [w for w in words if len(w) > 3], 1, 0.8)
        return close[0] if close else word

    return re.sub(r"[a-z]+", mend, text)


def parse(text: Any, trusses: list[dict[str, Any]]) -> Plan:
    bars = _bar_words(trusses)
    clean = _correct(" ".join(str(text or "").lower()[:MAX_TEXT].replace("-", " ").split()), _vocabulary(bars))
    plan = Plan([])
    whole = _Words(clean)
    if found := whole.take(r"(\d{2,3}) ?bpm"):
        plan.bpm = chasers.clamp_bpm(re.sub(r"\D", "", found.group(0)))
    if found := whole.take(r"every (?:\d+ )?beats?"):
        number = re.sub(r"\D", "", found.group(0))
        plan.beats = chasers.clamp_beats(number or 1)
    for pattern, direction in DIRECTIONS:
        if whole.take(pattern):
            plan.direction = direction
    if speed := whole.take_from(SPEEDS):
        plan.speed = SPEEDS[speed]
    if fade := whole.take_from(FADES):
        plan.fade = FADES[fade]
    chunks: list[str] = []
    for chunk in re.split(r"[,;.+&\n]|\bwith\b|\bwhile\b|\bthen\b|\bplus\b", whole.text):
        pieces = re.split(r"\band\b", chunk)
        joined = [pieces[0]]
        for piece in pieces[1:]:
            # "red front and blue back" is two parts, "red and blue back" is one.
            before, now = _part(_Words(joined[-1]), bars), _part(_Words(piece), bars)
            if before.picks and now.picks and (now.colours or now.level is not None):
                joined.append(piece)
            else:
                joined[-1] += " " + piece
        chunks += joined
    carried: Part | None = None
    for chunk in chunks:
        words = _Words(chunk)
        part = _part(words, bars)
        for word in re.findall(r"[^\W\d_]+", words.text):
            if word not in STOP and word not in plan.unknown:
                plan.unknown.append(word)
        if part.empty:
            continue
        last = plan.parts[-1] if plan.parts else carried
        only_how = not part.colours and not part.picks
        if last is not None and (only_how or (not part.picks and not last.picks)):
            _merge(last, part)
        elif only_how:
            carried = part  # "slow chase, blue back"
            continue
        else:
            if carried is not None and not plan.parts:
                _merge(part, carried)
            plan.parts.append(part)
        if last is carried and carried is not None and not plan.parts:
            plan.parts.append(carried)
        carried = None if plan.parts else carried
    if carried is not None and not plan.parts:
        plan.parts.append(carried)
    return plan


def _merge(into: Part, more: Part) -> None:
    into.colours += [c for c in more.colours if c not in into.colours]
    into.names += [n for n in more.names if n not in into.names]
    into.blend = into.blend or more.blend
    into.pattern = into.pattern or more.pattern
    if into.level is None:
        into.level = more.level


def _part(words: _Words, bars: dict[str, list[str]]) -> Part:
    part = Part()
    if found := words.take(r"\d{1,3} ?(?:%|percent)"):
        part.level = min(100, int(re.sub(r"\D", "", found.group(0))))
    if found := re.search(r"\d{1,3} ?%", words.text):
        part.level = min(100, int(re.sub(r"\D", "", found.group(0))))
        words.text = words.text.replace(found.group(0), " | ", 1)
    for kind, names in KINDS.items():
        if words.take_all(names):
            part.kinds.add(kind)
    # Exact bar names first ("foh 2"), so their words are not read as "foh".
    for name in words.take_all(bars):
        part.bars += [i for i in bars[name] if i not in part.bars]
    for name in words.take_all({**COLOURS, **PALETTES}):
        found_colours = PALETTES.get(name) or (COLOURS[name],)
        part.blend = part.blend or name in PALETTES
        part.names.append(name)
        part.colours += [c for c in found_colours if c not in part.colours]
        if name == "rainbow":
            part.pattern = "gradient"
    if name := words.take_from(HEAD_PATTERNS):
        part.pattern = HEAD_PATTERNS[name]
    elif name := words.take_from(PATTERNS):
        part.pattern = PATTERNS[name]
    if name := words.take_from(TARGETS):
        part.target = TARGETS[name]
    if part.kinds == {"head"} and not part.target:
        if words.take("centre|center|middle|stage"):
            part.target = "centre"
    if name := words.take_from(SIDES):
        part.side = {"center": "centre", "middle": "centre"}.get(name, name)
    if name := words.take_from(LEVELS):
        part.level = LEVELS[name] if part.level is None else part.level
    return part


# ------------------------------------------------------------- to the lights


def kind_of(fx: dict[str, Any]) -> str:
    profile = fixture_profiles.get(fx.get("mode"))
    return "head" if profile.moving else "colour" if profile.has_color else "white"


def _is_warm(colour: tuple[int, int, int]) -> bool:
    """A colour that a white-only lamp can pass for."""
    r, g, b = colour
    return r >= 200 and g >= 120 and r >= g >= b


def _chosen(part: Part, fixtures: list[dict[str, Any]], notes: list[str]) -> list[dict[str, Any]]:
    kinds = set(part.kinds)
    if part.target or part.pattern in chasers.MOTION_PATTERNS:
        kinds.add("head")
    lit = [fx for fx in fixtures if not kinds or kind_of(fx) in kinds]
    if part.bars:
        lit = [fx for fx in lit if str(fx.get("truss_id")) in part.bars]
    if part.side:
        low, high = SIDES[part.side]
        lit = [fx for fx in lit if low <= float(fx.get("x", 0.5)) <= high]
    if not kinds:
        colours = part.colours or [WHITE]
        # Nobody asked for these by name: only light what suits the picture.
        if part.level != 0:
            lit = [fx for fx in lit if kind_of(fx) != "head"]
            if not all(map(_is_warm, colours)):
                left = [fx for fx in lit if kind_of(fx) == "colour"]
                if left and len(left) < len(lit):
                    notes.append("White-only lights stay off: they cannot make this colour.")
                    lit = left
    return lit


def _brightness(lit: list[dict[str, Any]]) -> set[int]:
    """The channels that make these lights brighter or darker."""
    out: set[int] = set()
    for fx in lit:
        roles = fixture_profiles.get(fx.get("mode")).roles
        base = fixture_profiles.base_channel(fx)
        names = ("dimmer",) if "dimmer" in roles else ("r", "g", "b", "w")
        out.update(base + roles[name] for name in names if name in roles)
    return out


def _scaled(channels: dict[int, int], level: int, dimmed: set[int]) -> dict[int, int]:
    if level >= 100:
        return channels
    return {ch: round(v * level / 100) if ch in dimmed else v for ch, v in channels.items()}


def _pointed(fx: dict[str, Any], at: tuple[float, float]) -> dict[int, int]:
    axes = set(fixture_profiles.motion_channels(fx))
    values = (0, 0, 0, 0, 0, at[0] / 255, at[1] / 255)
    return {ch: v for ch, v in fixture_profiles.render(fx, values) if ch in axes}


def _across(colours: list[tuple[int, int, int]], place: float) -> tuple[int, int, int]:
    """The colour at 0-1 across the rig, blended between neighbours."""
    spot = place * (len(colours) - 1)
    i = min(int(spot), len(colours) - 2)
    return tuple(round(a + (b - a) * (spot - i)) for a, b in zip(colours[i], colours[i + 1]))  # type: ignore[return-value]


def _still(part: Part, lit: list[dict[str, Any]]) -> dict[int, int]:
    colours = part.colours or [WHITE]
    level = 100 if part.level is None else part.level
    slots = chasers.order_slots(lit, "ltr")
    out: dict[int, int] = {}
    for i, slot in enumerate(slots):
        if len(colours) == 1:
            colour = colours[0]
        elif part.blend:
            colour = _across(colours, i / max(1, len(slots) - 1))
        else:
            colour = colours[i % len(colours)]
        for fx in slot:
            out.update(chasers.fixture_state(fx, colour if level else None))
    return _scaled(out, level, _brightness(lit))


def _steps(part: Part, lit: list[dict[str, Any]], direction: str, homes: dict[str, tuple[float, float]]) -> list[dict[str, Any]]:
    colours = part.colours or [WHITE]
    level = 100 if part.level is None else part.level
    if part.pattern in chasers.MOTION_PATTERNS:
        steps = chasers.motion_steps(lit, part.pattern, direction, lambda fx: homes.get(str(fx.get("id"))))
        still = _still(part, lit)
        return [{**step, "channels": {**still, **step["channels"]}} for step in steps]
    if part.pattern in ("pulse", "flash"):
        full = _still(part, lit)
        low = _scaled(full, 25 if part.pattern == "pulse" else 0, _brightness(lit))
        return [{"label": "Up", "channels": full}, {"label": "Down", "channels": low}]
    if part.pattern in ("gradient", "colours", "rotate") and len(colours) == 1:
        # One colour cannot change: let its brightness travel instead.
        colours = [colours[0], tuple(round(v * 0.12) for v in colours[0])]
    steps = chasers.make_steps(lit, part.pattern, colours, direction)
    dimmed = _brightness(lit)
    for step in steps:
        step["channels"] = _scaled(step["channels"], level, dimmed)
    return steps


def _describe(part: Part, lit: list[dict[str, Any]], animated: bool, direction: str, trusses: list[dict[str, Any]]) -> str:
    kinds = {kind_of(fx) for fx in lit}
    noun = {"head": "moving head", "colour": "colour light", "white": "white light"}[kinds.pop()] if len(kinds) == 1 else "light"
    text = f"{len(lit)} {noun}{'' if len(lit) == 1 else 's'}"
    if part.bars:
        text += " on " + " + ".join(str(t.get("label")) for t in trusses if str(t.get("id")) in part.bars)
    if part.side:
        text += f", {part.side} side" if part.side != "centre" else ", middle"
    if part.level == 0:
        return text + ": off"
    details = [" + ".join(part.names) if part.names else "white"]
    if animated:
        details.append(PATTERN_TEXT.get(part.pattern, part.pattern))
        if part.pattern not in ("pulse", "flash", "colours") and direction != "ltr":
            details.append({"rtl": "right to left", "out": "from the middle out", "in": "from the sides in"}[direction])
    if part.target:
        details.append({"podium": "on the podium", "audience": "on the audience", "centre": "on the stage",
                        "fan": "fanned out", "cross": "crossed"}[part.target])
    if part.level is not None:
        details.append(f"{part.level} %")
    return text + ": " + ", ".join(details)


def make(text: Any, fixtures: list[dict[str, Any]], trusses: list[dict[str, Any]], aim_head: HeadAim) -> dict[str, Any]:
    """{ok, kind, entry, understood, notes, unknown, moves} for a description.

    ``aim_head(fx, target, index, count)`` gives pan/tilt bytes for a head, or
    None when it cannot reach the target.
    """
    plan = parse(text, trusses)
    if not plan.parts:
        return {"ok": False, "unknown": plan.unknown,
                "error": "Say a colour, some lights or a movement, for example: blue back, warm front."}
    notes: list[str] = []
    understood: list[str] = []
    still: dict[int, int] = {}
    steps: list[dict[str, Any]] = []
    moved: Part | None = None
    moves = False
    used: set[str] = set()
    # "blue, amber front": the part for every light goes below the others.
    for part in sorted(plan.parts, key=lambda p: p.picks):
        lit = _chosen(part, fixtures, notes)
        if not lit:
            what = "moving heads" if part.target or part.kinds == {"head"} else "lights like that"
            notes.append(f"No {what} there on this rig.")
            continue
        used.update(str(fx.get("id")) for fx in lit)
        homes: dict[str, tuple[float, float]] = {}
        heads = sorted((fx for fx in lit if kind_of(fx) == "head"), key=lambda fx: float(fx.get("x", 0.5)))
        if part.level != 0:
            for i, fx in enumerate(heads):
                at = aim_head(fx, part.target, i, len(heads))
                if at is not None:
                    homes[str(fx.get("id"))] = at
                elif part.target:
                    notes.append(f"{fx.get('label') or 'A head'} cannot be pointed there (out of reach, or the audience is protected).")
        animated = bool(part.pattern) and moved is None and part.level != 0
        if part.pattern and moved is not None and part.level != 0:
            notes.append("One movement at a time: the first one moves, the rest stands still.")
        understood.append(_describe(part, lit, animated, plan.direction, trusses))
        if animated:
            steps = _steps(part, lit, plan.direction, homes)
            moved = part
            for step in steps:
                for ch in step["channels"]:
                    still.pop(ch, None)
            moves = part.pattern in chasers.MOTION_PATTERNS
        else:
            layer = _still(part, lit)
            for step in steps:
                for ch in layer:
                    step["channels"].pop(ch, None)
            still.update(layer)
        if part.target and not moves:
            for fx in heads:
                if str(fx.get("id")) in homes:
                    still.update(_pointed(fx, homes[str(fx.get("id"))]))
    if not used:
        return {"ok": False, "unknown": plan.unknown, "error": notes[0] if notes else "No lights match."}
    rest = [fx for fx in fixtures if str(fx.get("id")) not in used]
    for fx in rest:
        for ch, value in chasers.fixture_state(fx, None).items():
            still.setdefault(ch, value)
    if rest:
        understood.append(f"The other {len(rest)} lights: off")
    name = looks.clean_name(text)
    if len(" ".join(str(text).split())) > len(name):
        name = name.rsplit(" ", 1)[0]  # cut between words
    name = name.strip(" ,;.")
    name = name[:1].upper() + name[1:]
    out = {"ok": True, "understood": understood, "notes": list(dict.fromkeys(notes)), "unknown": plan.unknown,
           "moves": moves}
    if moved is None or not steps:
        fade = {-2: 6000, -1: 3000, 1: 300, 2: 0}.get(plan.speed or 0, looks.DEFAULT_FADE_MS)
        channels = {ch: v for ch, v in still.items() if 1 <= ch <= looks.MAX_CHANNEL}
        return {**out, "kind": "look", "entry": {"name": name, "fade_ms": 0 if plan.fade == 0 else fade, "channels": channels}}
    group = "head" if moves else moved.pattern
    speed = plan.speed or 0
    beats = plan.beats or BEATS.get(group, BEATS[""])[speed + 2]
    fade = plan.fade if plan.fade is not None else 100 if moves or group in SMOOTH else 60 if speed < 0 and group != "flash" else 0
    settings = chasers.normalize_settings({
        "beats": beats, "fade": fade, "order": "loop",
        "sync": "bpm" if plan.bpm else "music", "bpm": plan.bpm or chasers.DEFAULT_BPM,
    })
    for step in steps:
        step["channels"] = {**still, **step["channels"]}
    understood.append(f"One step every {settings['beats']:g} beat{'s' if settings['beats'] > 1 else ''}, "
                      + (f"at {plan.bpm:g} BPM" if plan.bpm else "with the music"))
    return {**out, "kind": "chaser", "entry": {"name": name, **settings, "steps": steps}}


def set_recipes(mood: str, fixtures: list[dict[str, Any]], trusses: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(name, description) of a matching set for this rig."""
    title = mood.capitalize()
    kinds = {kind_of(fx) for fx in fixtures}
    recipes = [("full", f"{mood} full"), ("low", f"{mood} dim"), ("wave", f"slow {mood} wave"),
               ("chase", f"{mood} chase"), ("pulse", f"{mood} pulse"), ("sparkle", f"fast {mood} sparkle")]
    if len(trusses) > 1:
        recipes.insert(2, ("speech", f"{mood} back 40%, warm front"))
    if "head" in kinds:
        recipes += [("beams", f"{mood} dim, beams crossed"), ("moving", f"{mood} dim, beams circle slow")]
    return [(f"{title} {name}", text) for name, text in recipes]
