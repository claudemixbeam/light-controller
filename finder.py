"""Find lights: work out an unknown light's address and what its channels do.

DMX is one way, so the person watches: this module brings channels up, asks,
and decides what to try next. It is a plain state machine without I/O. The
engine lays ``frame`` over the finished show frame and passes answers to
``act``; every answer carries the ``seq`` of the question it belongs to, so a
double tap cannot answer the next one.

Phases: off -> search -> identify -> review -> place -> repeat (and place
again) -> done.

Most lights stay dark until two or more channels are up (dimmer and red, or
shutter and dimmer). So the search looks for a *run*: the shortest one from the
start of the block that lights up ends on the last channel needed, and the
shortest one ending there starts on the first. Both ends are then known to
matter; that run stays up while the other channels are tried one by one.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from fixture_profiles import ROLES, Profile, clean_type_name

# What a channel can be: the engine's roles plus channels held at one value.
KINDS: dict[str, str] = {
    "dimmer": "Dimmer", "r": "Red", "g": "Green", "b": "Blue", "w": "White",
    "pan": "Pan", "pan_fine": "Pan fine", "tilt": "Tilt", "tilt_fine": "Tilt fine",
    "shutter": "Shutter", "strobe": "Strobe", "colour": "Colour wheel", "gobo": "Gobo",
    "other": "Other", "nothing": "Unused",
}
BLOCK_SIZES = (32, 64, 128, 512)
DMX = 512
FADE_SEC = 0.6      # a full 0-255 move
SWEEP_SEC = 5.0     # one there-and-back of the channel being tried
ZERO_SEC = 0.5      # keep sending 0 this long, in case one frame is skipped
DARKEN_SEC = 10.0   # the same after a restart, while the output reconnects
IDLE_SEC = 600.0    # nobody answers: turn everything off
MAX_SPAN = 64       # most channels between the two a light needs to show
FORWARD_IDLE = 6    # stop after this many channels in a row that do nothing
BACKWARD_IDLE = 3
MAX_GAP = 16        # most unused channels between two identical lights
MAX_HISTORY = 300

_UNDO = (
    "phase", "free", "a", "b", "lo", "hi", "step", "lit", "kinds", "holds", "channel", "value",
    "forward_done", "backward_done", "start_addr", "spacing", "tries", "skipped",
)


def parse_channels(text: Any) -> set[int]:
    """"5, 10-12" -> {5, 10, 11, 12}."""
    out: set[int] = set()
    for part in re.split(r"[,\s]+", str(text or "")[:2000].strip()):
        if not part:
            continue
        match = re.fullmatch(r"(\d{1,3})(?:-(\d{1,3}))?", part, re.ASCII)
        low = int(match[1]) if match else 0
        high = int(match[2] or low) if match else 0
        if not 1 <= low <= high <= DMX:
            raise ValueError(f"Never touch: '{part[:20]}' is not a channel or range like 10-12.")
        out.update(range(low, high + 1))
    return out


class Finder:
    def __init__(self) -> None:
        self.seq = 0
        self.note = ""
        self.universe = 1
        self.avoid: set[int] = set()
        self.used: set[int] = set()
        self.block = 128
        self.found = 0          # lights placed in this session
        self.type_key = ""
        self.width = 0
        self.pattern: dict[int, int] = {}  # offset -> value that lights the type
        self.sweep_at = 0.0
        self.touched = 0.0
        self._out: dict[int, list[float]] = {}  # channel -> [value, send zeros until]
        self._last: float | None = None
        self._clear()

    def _clear(self) -> None:
        self.phase = "off"
        self.free: list[int] = []
        self.a = self.b = self.lo = self.hi = 0
        self.step = "block"
        self.lit: tuple[int, int] = (0, 0)
        self.kinds: dict[int, str] = {}
        self.holds: dict[int, int] = {}
        self.channel = 0
        self.value: int | None = None
        self.forward_done = self.backward_done = False
        self.start_addr = 0
        self.spacing = 0
        self.tries = 0
        self.skipped: set[int] = set()
        self._history: list[dict[str, Any]] = []

    @property
    def active(self) -> bool:
        return self.phase != "off"

    # -- start and stop -------------------------------------------------
    def start(self, universe: int, used: set[int], avoid: set[int], block: int, now: float) -> None:
        """``used``: channels of patched lights. ``avoid``: never drive these."""
        if not set(range(1, DMX + 1)) - used - avoid:
            raise ValueError(f"Universe {universe} has no free channels.")
        self._clear()
        self.universe, self.used, self.avoid = universe, set(used), set(avoid)
        self.block = block if block in BLOCK_SIZES else 128
        self.found = 0
        self.note = ""
        self._search(1)
        self._asked(now)

    def stop(self, note: str = "") -> None:
        """End the search; ``frame`` then fades every channel back to 0."""
        self._clear()
        self.note = note
        self.seq += 1

    def kill(self, note: str = "") -> list[tuple[int, int]]:
        """End it now (Blackout): the zeros to send."""
        zeros = [(ch, 0) for ch in sorted(self._out)]
        self._out.clear()
        if self.active:
            self.stop(note)
        return zeros

    def darken(self, channels: Any, now: float) -> None:
        """Turn off what a stopped engine left up."""
        for ch in channels:
            if type(ch) is int and 1 <= ch <= 4 * DMX:
                self._out[ch] = [0.0, now + DARKEN_SEC]

    def lit_channels(self) -> list[int]:
        return sorted(self._out)

    def _asked(self, now: float) -> None:
        self.seq += 1
        self.sweep_at = self.touched = now

    # -- answers --------------------------------------------------------
    def act(self, action: str, msg: dict[str, Any], used: set[int], now: float) -> None:
        """One tap. Raises ValueError, changing nothing, when it makes no sense."""
        handler = {
            "answer": self._answer, "again": self._again, "kind": self._kind, "value": self._value,
            "pick": self._pick, "last": self._no_more, "back": self._back, "skip": self._skip,
            "placed": self._placed, "finish": self._finish, "next": self._next,
        }.get(action)
        if handler is None:
            raise ValueError("Unknown Find lights command.")
        if not self.active:
            raise ValueError("Find lights is not running.")
        if msg.get("seq") != self.seq:
            return  # a double tap, or a page that is one question behind
        before = {name: copy.copy(getattr(self, name)) for name in _UNDO}
        steps = len(self._history)
        self.used = set(used)
        try:
            handler(msg)
        except ValueError:
            for name, value in before.items():
                setattr(self, name, value)
            raise
        if action in ("answer", "kind", "last", "pick", "skip") and len(self._history) == steps:
            self._history = [*self._history[1 - MAX_HISTORY:], before]
        elif action in ("placed", "finish", "next"):
            self._history = []  # those lights are in the rig now
        if action == "value":
            self.touched = now  # same question, no new sweep
        else:
            self._asked(now)

    def _expect(self, *phases: str) -> None:
        if self.phase not in phases:
            raise ValueError("That does not fit the current step.")

    def _again(self, _msg: dict[str, Any]) -> None:
        # Down and up once more: the fade starts over from dark.
        for entry in self._out.values():
            entry[0] = 0.0
        self.value = None

    def _back(self, _msg: dict[str, Any]) -> None:
        if self._history:
            for name, value in self._history.pop().items():
                setattr(self, name, value)

    def _answer(self, msg: dict[str, Any]) -> None:
        self._expect("search", "repeat")
        yes = msg.get("yes")
        if not isinstance(yes, bool):
            raise ValueError("Answer yes or no.")
        if self.phase == "repeat":
            self._repeat_answer(yes)
            return
        if self.step == "block":
            if not yes:
                self._next_block()
                return
            self.step, self.lo, self.hi = "end", self.a, self.b
        elif self.step == "end":
            middle = (self.lo + self.hi) // 2
            self.lo, self.hi = (self.lo, middle) if yes else (middle + 1, self.hi)
        else:
            middle = (self.lo + self.hi + 1) // 2
            self.lo, self.hi = (middle, self.hi) if yes else (self.lo, middle - 1)
        if self.step == "end" and self.lo == self.hi:
            self.b = self.hi
            self.step, self.lo = "start", max(self.a, self.b - MAX_SPAN + 1)
        if self.step == "start" and self.lo == self.hi:
            self.lit = (self.free[self.lo], self.free[self.b])
            self.phase = "identify"
            self.kinds, self.holds = {}, {}
            self.forward_done = self.backward_done = False
            self._advance()

    # -- search ---------------------------------------------------------
    def _search(self, first: int) -> None:
        """Look for a light from channel ``first`` on."""
        taken = self.used | self.avoid | self.skipped
        self.free = [ch for ch in range(first, DMX + 1) if ch not in taken]
        self.phase, self.step = ("search", "block") if self.free else ("done", "block")
        self.a, self.b = 0, min(self.block, len(self.free)) - 1

    def _next_block(self) -> None:
        if self.b >= len(self.free) - 1:
            self.phase = "done"
            return
        # Overlap by half, so a light across the edge is whole in the next one.
        self.a += self.block // 2
        self.b = min(self.a + self.block, len(self.free)) - 1

    def up_channels(self) -> list[int]:
        """Channels brought up for the current yes/no question."""
        if self.phase != "search":
            return []
        if self.step == "block":
            low, high = self.a, self.b
        elif self.step == "end":
            low, high = self.a, (self.lo + self.hi) // 2
        else:
            low, high = (self.lo + self.hi + 1) // 2, self.b
        return self.free[low:high + 1]

    def _from_here(self) -> int:
        return self.free[self.a] if self.free else 1

    def _skip(self, _msg: dict[str, Any]) -> None:
        """Leave this light alone and look for the next."""
        self._expect("identify", "review")
        self.skipped = self.skipped | set(range(self.first, self.first + self.span))
        self._search(self._from_here())

    def _next(self, _msg: dict[str, Any]) -> None:
        self._expect("done")
        self._search(self._from_here())

    def _finish(self, _msg: dict[str, Any]) -> None:
        self._expect("place", "repeat")
        self.phase = "done"

    # -- identify -------------------------------------------------------
    def _open(self, channel: int) -> bool:
        return 1 <= channel <= DMX and channel not in self.used

    def _idle_run(self, channel: int, back: int, edge: int) -> int:
        """Channels in a row that did nothing, up to ``channel``."""
        count = 0
        while (channel - edge) * back < 0 and self.kinds.get(channel, "") in ("nothing", ""):
            count += channel in self.kinds
            channel += back
        return count

    def _advance(self) -> None:
        """Pick the next channel to try, or go to the review."""
        self.value = None
        low, high = self.lit
        for channel in range(low, high + 1):
            if not self.forward_done and channel not in self.kinds and channel not in self.avoid and self._open(channel):
                self.channel = channel
                return
        for name, channel, step, edge, most in (
            ("forward_done", high + 1, 1, high, FORWARD_IDLE),
            ("backward_done", low - 1, -1, low, BACKWARD_IDLE),
        ):
            if getattr(self, name):
                continue
            while self._open(channel) and (channel in self.kinds or channel in self.avoid):
                channel += step
            if self._open(channel) and self._idle_run(channel - step, -step, edge) < most:
                self.channel = channel
                return
            setattr(self, name, True)
        self.channel = 0
        self.phase = "review"

    def _kind(self, msg: dict[str, Any]) -> None:
        self._expect("identify")
        kind = msg.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("Pick what the channel does.")
        if kind in ROLES:
            for channel, other in self.kinds.items():
                if other == kind and channel != self.channel:
                    raise ValueError(
                        f"{KINDS[kind]} is already channel {channel}. Tap that one to change it, "
                        "or pick Other if this light has two."
                    )
        self.kinds = {**self.kinds, self.channel: kind}
        self.holds = {ch: value for ch, value in self.holds.items() if ch != self.channel}
        if self.value is not None and kind not in ROLES:
            self.holds[self.channel] = self.value
        self._advance()

    def _value(self, msg: dict[str, Any]) -> None:
        self._expect("identify")
        value = msg.get("value")
        if value is not None and (type(value) is not int or not 0 <= value <= 255):
            raise ValueError("A channel goes from 0 to 255.")
        self.value = value

    def _pick(self, msg: dict[str, Any]) -> None:
        self._expect("identify", "review")
        channel = msg.get("channel")
        if type(channel) is not int or channel not in self.kinds:
            raise ValueError("Pick a channel from the list.")
        self.phase, self.channel, self.value = "identify", channel, None

    def _no_more(self, _msg: dict[str, Any]) -> None:
        """Another light reacted, or this light has no more channels this way."""
        self._expect("identify")
        if self.channel < self.lit[0]:
            self.backward_done = True
        else:
            self.forward_done = True
        self._advance()

    def rest(self, channel: int) -> int:
        """Value of a channel of this light while another one is tried."""
        if channel in self.holds:
            return self.holds[channel]
        kind = self.kinds.get(channel)
        if kind in ("pan", "tilt"):
            return 128
        if kind in ("dimmer", "shutter") or channel in self.lit:
            return 255  # both ends of the run are needed to see any light
        if kind in ("r", "g", "b", "w", None) and self.lit[0] < channel < self.lit[1]:
            return 255
        return 0

    @property
    def first(self) -> int:
        """First channel that does something."""
        return min([self.lit[0], *(ch for ch, kind in self.kinds.items() if kind != "nothing")])

    @property
    def span(self) -> int:
        last = max([self.lit[1], *(ch for ch, kind in self.kinds.items() if kind != "nothing")])
        return last - self.first + 1

    # -- save, place, repeat ---------------------------------------------
    def build_type(self, name: Any, first: Any, width: Any, used: set[int]) -> Profile:
        """The light as an ordinary fixture type."""
        self._expect("review")
        label = clean_type_name(name)
        if not label:
            raise ValueError("Give the light a name.")
        if type(first) is not int or type(width) is not int or width < 1 or first < 1 or first + width - 1 > DMX:
            raise ValueError("The light must fit in channels 1 to 512.")
        roles = {kind: ch - first for ch, kind in self.kinds.items() if kind in ROLES}
        for ch, kind in sorted(self.kinds.items()):
            if kind != "nothing" and not first <= ch < first + width:
                raise ValueError(f"{KINDS[kind]} is channel {ch}, outside {first} to {first + width - 1}.")
        clash = sorted(set(range(first, first + width)) & used)
        if clash:
            raise ValueError(f"Channel {clash[0]} already belongs to another light.")
        if not roles:
            raise ValueError("Name at least one channel the app can drive, such as Dimmer or Red.")
        for axis in ("pan", "tilt"):
            if f"{axis}_fine" in roles and axis not in roles:
                raise ValueError(f"{KINDS[axis]} fine needs a {KINDS[axis]} channel too.")
        if ("pan" in roles) != ("tilt" in roles):
            raise ValueError("A moving light needs both Pan and Tilt. Mark the one you have as Other to hold it still.")
        channels = range(first, first + width)
        return Profile(
            key=re.sub(r"[^A-Z0-9]+", "_", label.upper(), flags=re.ASCII).strip("_") or "LIGHT",
            label=f"{width}ch {label}",
            width=width,
            roles=roles,
            defaults=tuple(
                (ch - first, self.rest(ch)) for ch in channels
                if self.kinds.get(ch) not in ROLES and ch not in self.avoid
            ),
            channel_names=tuple(
                "Not driven" if ch in self.avoid else KINDS[self.kinds.get(ch, "nothing")] for ch in channels
            ),
            source="found",
        )

    def saved(self, profile: Profile, first: int, now: float | None = None) -> None:
        """The type is stored: keep the light up while it gets its place."""
        self.touched = self.touched if now is None else now
        self.type_key, self.width = profile.key, profile.width
        self.pattern = dict(profile.defaults)
        for role, offset in profile.roles.items():
            self.pattern[offset] = {"pan": 128, "tilt": 128, "pan_fine": 0, "tilt_fine": 0}.get(role, 255)
        self.phase, self.start_addr = "place", first
        self.spacing, self.tries = 0, 0
        self._history = []
        self.seq += 1

    def _candidate(self, start: int) -> None:
        blocked = self.used & set(range(start, start + self.width))
        if start + self.width - 1 > DMX or blocked or self.avoid & {start + offset for offset in self.pattern}:
            self.phase = "done"
            return
        self.phase, self.start_addr = "repeat", start

    def _placed(self, _msg: dict[str, Any]) -> None:
        self._expect("place")
        self.found += 1
        self._candidate(self.start_addr + (self.spacing or self.width))

    def _repeat_answer(self, yes: bool) -> None:
        if yes:
            self.spacing = self.spacing or self.width + self.tries
            self.phase = "place"
        elif self.spacing or self.tries >= MAX_GAP:
            self.phase = "done"
        else:
            self.tries += 1
            self._candidate(self.start_addr + 1)

    # -- output ----------------------------------------------------------
    def targets(self, now: float) -> dict[int, int]:
        """{channel in the universe: value} the current question needs."""
        if self.phase == "search":
            return dict.fromkeys(self.up_channels(), 255)
        if self.phase in ("identify", "review"):
            channels = {*range(self.lit[0], self.lit[1] + 1), *self.kinds}
            out = {ch: self.rest(ch) for ch in channels if self._open(ch) and ch not in self.avoid}
            if self.phase == "identify":
                rest = self.rest(self.channel)
                wave = (1 - math.cos(2 * math.pi * (now - self.sweep_at) / SWEEP_SEC)) / 2
                out[self.channel] = (
                    self.value if self.value is not None
                    else round(rest + (255 - rest if rest < 128 else -rest) * wave)
                )
            return out
        if self.phase in ("place", "repeat"):
            return {self.start_addr + offset: value for offset, value in self.pattern.items()}
        return {}

    def frame(self, now: float) -> list[tuple[int, int]]:
        """Values to lay over this frame, moving gently towards the targets."""
        if self.active and now - self.touched > IDLE_SEC:
            self.stop("Stopped: no answer for ten minutes.")
        if not self.active and not self._out:
            self._last = None
            return []
        elapsed = 0.02 if self._last is None else max(0.0, min(0.1, now - self._last))
        self._last = now
        most = 255 * elapsed / FADE_SEC
        base = (self.universe - 1) * DMX
        targets = {base + ch: value for ch, value in self.targets(now).items()}
        for ch in targets:
            self._out.setdefault(ch, [0.0, 0.0])
        frame = []
        for ch in sorted(self._out):
            entry = self._out[ch]
            goal = targets.get(ch, 0)
            entry[0] += max(-most, min(most, goal - entry[0]))
            if ch in targets or entry[0] > 0:
                entry[1] = max(entry[1], now + ZERO_SEC)
            elif now > entry[1]:
                del self._out[ch]
                continue
            frame.append((ch, round(entry[0])))
        return frame

    # -- the page ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"phase": self.phase, "seq": self.seq, "note": self.note}
        if not self.active:
            return out
        out.update(universe=self.universe, found=self.found, back=bool(self._history))
        if self.phase == "search":
            up = self.up_channels()
            left = 0 if self.step == "block" else math.ceil(math.log2(self.hi - self.lo + 1))
            out.update(step=self.step, up=[up[0], up[-1]], left=left + (6 if self.step == "end" else 0))
        elif self.phase in ("identify", "review"):
            out.update(
                channel=self.channel, value=self.value, lit=list(self.lit), first=self.first, width=self.span,
                channels=[[ch, kind, self.holds.get(ch)] for ch, kind in sorted(self.kinds.items())],
            )
        elif self.phase in ("place", "repeat"):
            out.update(type=self.type_key, start=self.start_addr, width=self.width)
        return out
