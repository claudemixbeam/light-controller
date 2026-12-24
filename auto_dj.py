"""Causal section estimates and a session-only audio lighting layer."""
from __future__ import annotations

import math

# Intensity, beat accent, travel, speed. None can raise the operator's cap.
PERSONALITIES = {
    "Subtle": (.76, .5, .42, .6),
    "Balanced": (1., 1., .8, 1.),
    "Energetic": (1.06, 1.16, .94, 1.12),
    "Festival": (1.12, 1.35, 1., 1.25),
}
GENRES = {
    "EDM": (1.18, 1., (.85, .9, 1.)),
    "Rock": (1.08, .9, (1., .8, .68)),
    "Acoustic": (.58, .5, (1., .92, .75)),
    "Neutral": (1., 1., (1., 1., 1.)),
}

# Base intensity, beat lift, sweep width, sweep rate, RGB.
STYLES = {
    "Intro":     (.22, .10, .18, .35, (.28, .50, 1)),
    "Verse":     (.32, .23, .35, .60, (.20, .90, .86)),
    "Build":     (.45, .32, .60, .85, (1, .44, .12)),
    "Drop":      (.66, .34, 1., 1., (1, .16, .46)),
    "Chorus":    (.55, .32, .82, .95, (.60, .26, 1)),
    "Breakdown": (.18, .06, .12, .25, (.20, .32, .78)),
    "Speech":    (.44, 0., 0., 0., (1, .82, .61)),
    "Silence":   (0., 0., 0., 0., (0., 0., 0.)),
}

# Second colour of a section, blended across the rig, and how much of it.
ACCENTS = {
    "Intro":     ((.05, .75, .90), .8),
    "Verse":     ((.10, .30, 1.), .8),
    "Build":     ((1., .12, .10), .8),
    "Drop":      ((.35, .10, 1.), 1.),
    "Chorus":    ((1., .20, .60), 1.),
    "Breakdown": ((.42, .16, .80), .7),
    "Speech":    ((1., .82, .61), 0.),
    "Silence":   ((0., 0., 0.), 0.),
}
# Moving-head shape of a section; the others keep the plain sweep.
SHAPES = {"Verse": "mirror", "Build": "fan", "Drop": "circle", "Chorus": "figure8", "Breakdown": "cross"}


def shape(section, phase, index, x=.5):
    """(pan, tilt) in -1..1 for one head at ``x`` (0-1 across the stage)."""
    name = SHAPES.get(section)
    if name:  # the left and right half mirror each other
        side = -1 if x < .5 else 1
        angle = phase + abs(x - .5) * 2.6
    else:
        side = -1 if index % 2 else 1
        angle = phase + (index // 2) * .65
    if name == "mirror":
        return side * math.sin(angle), .35 * math.cos(angle * 2)
    if name == "fan":  # opens and rises, then closes
        spread = .5 - .5 * math.cos(angle)
        return side * spread, 1 - 2 * spread
    if name == "circle":
        return side * math.sin(angle), math.cos(angle)
    if name == "figure8":
        return side * math.sin(angle), .8 * math.sin(2 * angle)
    if name == "cross":
        return -side * (.6 + .4 * math.sin(angle)), .5 * math.cos(angle * .5)
    angle += .16 * math.sin(phase * .23)
    return side * math.sin(angle), math.cos(angle * .7)


def unit(x):
    return min(1., max(0., x)) if math.isfinite(x) else 0.


def smooth(a, b, dt, tau):
    return a + (b - a) * -math.expm1(-dt / tau)


class AutoDJ:
    def __init__(self):
        self.mode = "off"
        self.sensitivity = 50
        self.limit = 70
        self.delay = 3
        self.fallback = ""
        self.personality = "Balanced"
        self.adaptive = True
        self.sync = True
        self.variety = True
        self.travel = 80
        self.venue = ""
        self.reactions = {}
        self.reset()

    def reset(self):
        self.section = "Silence"
        self.reason = "Waiting for audio"
        self.last = self.started = self.quiet = None
        self.candidate = ""
        self.since = self.entered = 0.
        self.last_drop = self.last_build = -math.inf
        self.fast = self.slow = self.previous_bass = 0.
        self.style = STYLES["Silence"]
        self.accent = ACCENTS["Silence"]
        self.mix = 0.
        self.phase = 0.
        self.rendering = False
        self.armed = False
        self.blocked = ""
        self.fallback_channels = {}
        self.genre = "Neutral"
        self.reference = .5
        self.adjustment = 0.
        self.boundary = self.next_beat = None
        self.positions = {}
        self.dt = .022

    def settings(self):
        return {k: getattr(self, k) for k in ("mode", "limit", "sensitivity", "delay", "fallback",
                                            "personality", "adaptive", "sync", "variety", "travel", "venue", "reactions")}

    def configure(self, msg, names):
        if isinstance(msg.get("venue"), str) and isinstance(msg.get("reactions"), dict):
            self.venue = msg["venue"].strip()[:40]
            self.reactions = {k: v for k,v in msg["reactions"].items()
                              if k in GENRES and isinstance(v, str) and v in PERSONALITIES} if self.venue else {}
        for key, low, high in (("sensitivity", 0, 100), ("limit", 0, 100), ("delay", 1, 15), ("travel", 0, 100)):
            value = msg.get(key)
            if type(value) is int:
                setattr(self, key, max(low, min(high, value)))
        if isinstance(msg.get("personality"), str) and msg["personality"] in PERSONALITIES:
            self.personality = msg["personality"]
        for key in ("adaptive", "sync", "variety"):
            if type(msg.get(key)) is bool:
                setattr(self, key, msg[key])
        name = msg.get("fallback")
        if isinstance(name, str):
            self.fallback = name if name in names else ""
        mode = msg.get("mode")
        if mode in ("preview", "live", "off") and mode != self.mode:
            if mode == "off" or self.mode == "off":
                self.reset()
            self.mode = mode

    def suspend(self):
        if self.mode != "off":
            self.reset()
            self.mode = "preview"

    def status(self):
        # Evidence strength, not a probability of semantic correctness.
        stable = min(1., max(0., ((self.last or 0) - self.entered) / 2))
        confidence = "High" if stable >= .65 else "Medium"
        if self.candidate and self.candidate != self.section:
            confidence = "Low"
        if self.blocked or not self.armed:
            confidence = "Waiting"
        return {**self.settings(), "section": self.section, "reason": self.blocked or self.reason,
                "confidence": confidence, "genre": self.genre, "adjustment": round(self.adjustment),
                "effective": self.reactions.get(self.genre, self.personality),
                "grid": self.next_beat is not None and self.sync,
                "energy": round(self.fast * 100), "blocked": bool(self.blocked)}

    def colour_at(self, place):
        """The section's colours at 0-1 across the rig, drifting slowly."""
        colour, (second, amount) = self.style[4], self.accent
        if not self.variety:
            return colour
        part = amount * (.5 - .5 * math.cos(math.tau * place + self.phase * .4))
        return tuple(a + (b - a) * part for a, b in zip(colour, second))

    def move(self, index, x):
        return shape(self.section if self.variety else "", self.phase, index, x)

    def position(self, key, pan, tilt):
        """Limit travel per second independently of rendering frame rate."""
        x, y = self.positions.get(key, (pan, tilt))
        distance = math.hypot(pan - x, tilt - y)
        ratio = min(1., self.dt * (32 + .58 * self.travel) / max(distance, 1e-6))
        point = (x + ratio * (pan - x), y + ratio * (tilt - y))
        self.positions[key] = point
        return point

    def _select(self, now, target, reason, wait):
        if target != self.candidate:
            self.candidate, self.since = target, now
            self.boundary = None
        if now - self.since < wait:
            return
        if self.section != target:
            if self.sync and self.next_beat is not None and target in ("Verse", "Chorus", "Build", "Breakdown"):
                if self.boundary is None:
                    self.boundary = self.next_beat
                if now < self.boundary:
                    return
            self.section, self.entered = target, now
            if target == "Drop":
                self.last_drop = now
        self.reason = reason

    def step(self, now, bass, mid, high, audible, speech=False, period=None, next_beat=None, genre="Neutral"):
        """One update per engine frame. All time constants are in seconds."""
        dt = .022 if self.last is None else min(.25, max(0., now - self.last))
        self.last = now
        self.dt = dt
        self.next_beat = next_beat
        self.genre = genre if genre in GENRES else "Neutral"
        bass, mid, high = unit(bass), unit(mid), unit(high)
        energy = .45 * bass + .35 * mid + .20 * high if audible else 0.
        jump = bass - self.previous_bass
        self.previous_bass = smooth(self.previous_bass, bass if audible else 0., dt, .32)
        self.fast = smooth(self.fast, energy, dt, .32)
        self.slow = smooth(self.slow, energy, dt, 4.)
        if audible and not speech:
            self.reference = smooth(self.reference, energy, dt, 12.)
        self.adjustment = max(-15., min(15., (.5 - self.reference) * 65)) if self.adaptive else 0.
        sensitivity = max(0., min(100., self.sensitivity + self.adjustment))
        threshold = .76 - .0028 * sensitivity
        if not audible:
            if self.quiet is None:
                self.quiet = now
            if now - self.quiet >= self.delay:
                self.started = None
                self.reference = .5
                self.last_build = -math.inf
                self._select(now, "Silence", "Below noise gate for the selected delay", 0)
            else:
                self.candidate = ""
        else:
            self.quiet = None
            if self.started is None:
                self.started = now
                self.slow = self.fast = energy
                self._select(now, "Intro", "New signal above the noise gate", 0)
            age = now - self.started
            if speech:
                self._select(now, "Speech", "Fresh speech tag stronger than music", .35)
            elif self.section == "Drop" and now - self.entered < 4 * (period or .5):
                self.candidate = ""
            elif age < 3:
                self._select(now, "Intro", "Opening seconds of a new signal", 0)
            elif (now - self.last_build < 3 and now - self.last_drop > 8
                  and jump > .44 - .002 * sensitivity and energy > threshold):
                self._select(now, "Drop", "Bass returned sharply after a build", 0)
            elif self.fast < max(.16, .60 * self.slow):
                self._select(now, "Breakdown", "Energy fell below the recent baseline", .85)
            elif self.fast > self.slow + .17 - .001 * sensitivity and self.fast < threshold + .12:
                self._select(now, "Build", "Energy rising above the recent baseline", .65)
            elif self.fast > threshold:
                self._select(now, "Chorus", "Sustained high energy", 1.4)
            else:
                self._select(now, "Verse", "Steady energy between peaks", 1.)
            if self.section == "Build":
                self.last_build = now

        level, pulse, width, speed, colour = STYLES[self.section]
        power, lift, travel, pace = PERSONALITIES[self.reactions.get(self.genre, self.personality)]
        accent, motion, tint = GENRES[self.genre]
        if self.section != "Speech":
            level *= power
            pulse *= lift * accent
            width *= motion * travel * self.travel / 100
            speed *= pace
            colour = tuple(x * y for x, y in zip(colour, tint))
        a, b, c, d, rgb = self.style
        tau = .16 if self.section == "Drop" else min(.85, max(.3, period or .55))
        self.style = (smooth(a, level, dt, tau), smooth(b, pulse, dt, tau),
                      smooth(c, width, dt, .7), smooth(d, speed, dt, .5),
                      tuple(smooth(x, y, dt, tau) for x, y in zip(rgb, colour)))
        second, amount = ACCENTS[self.section]
        if self.section != "Speech":
            second = tuple(x * y for x, y in zip(second, tint))
        self.accent = (tuple(smooth(x, y, dt, tau) for x, y in zip(self.accent[0], second)),
                       smooth(self.accent[1], amount, dt, tau))
        self.mix = smooth(self.mix, float(self.section == "Silence" and self.armed), dt, .55)
        if audible:
            self.armed = True
