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
                                            "personality", "adaptive", "sync", "travel", "venue", "reactions")}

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
        for key in ("adaptive", "sync"):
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
        self.mix = smooth(self.mix, float(self.section == "Silence" and self.armed), dt, .55)
        if audible:
            self.armed = True
