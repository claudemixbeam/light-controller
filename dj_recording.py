"""Bounded Auto DJ take. Sample the generated layer before operator overrides."""
import chasers
import looks
import timeline

HZ = 10
MAX_SAMPLES = 300 * HZ
MAX_VALUES = 300_000


class Take:
    def __init__(self):
        self.active = False
        self.saving = False
        self.frames = []
        self.start = None
        self.notice = ""
        self.maximum = MAX_SAMPLES

    def status(self):
        return {"active": self.active, "saving": self.saving, "samples": len(self.frames), "max": self.maximum,
                "notice": self.notice}

    def stop(self, notice="Take ready"):
        if self.active:
            self.active = False
            self.notice = notice if self.frames else "No frames captured"

    def sample(self, now, section, updates):
        if not self.active:
            return
        if self.start is None:
            self.start = now
        index = int((now - self.start) * HZ + 1e-6)
        if index < len(self.frames):
            return
        channels = dict(updates)
        if not channels:
            self.stop("No audio-synced channels")
            return
        if not self.frames:
            self.maximum = min(MAX_SAMPLES, MAX_VALUES // len(channels), self.maximum)
        elif channels.keys() != self.frames[0]["channels"].keys():
            self.stop("Patch changed. Check the recorded addresses before using this take.")
            return
        # Hold the previous frame across scheduler gaps. Never synthesize hits.
        while self.frames and len(self.frames) < min(index, self.maximum):
            self.frames.append(self.frames[-1])
        if len(self.frames) < self.maximum:
            self.frames.append({"label": section, "channels": channels})
        if len(self.frames) >= self.maximum:
            self.stop("Recording limit reached")

    def build(self, name, shows, library):
        name = looks.clean_name(name)
        if not name or timeline.find(shows, name):
            raise ValueError("Choose a new show name.")
        if len(shows) >= timeline.MAX_SHOWS:
            raise ValueError("Timeline library full.")
        if self.active or not self.frames:
            raise ValueError("Stop a non-empty recording first.")
        clips, sources, markers = [], [], []
        for i, frame in enumerate(self.frames):
            if i == 0 or frame["label"] != self.frames[i - 1]["label"]:
                markers.append({"ms": i * 100, "name": frame["label"]})
        for start in range(0, len(self.frames), chasers.MAX_STEPS):
            if len(library) + len(sources) >= chasers.MAX_CHASERS:
                raise ValueError("More free chaser slots needed. Take retained.")
            steps = self.frames[start:start + chasers.MAX_STEPS]
            ref = chasers.unique_name(library + sources, f"{name[:30]} #{len(sources)+1}")
            sources.append({"name": ref, "steps": steps, **chasers.normalize_settings(
                {"sync": "bpm", "bpm": 150, "beats": .25, "order": "once"})})
            clips.append({"kind": "chaser", "ref": ref, "start_ms": start * 100,
                          "length_ms": len(steps) * 100, "colour": "#55cbb1"})
        show = timeline.normalize_show({"name": name, "length_ms": len(self.frames) * 100,
                                        "markers": markers, "tracks": [{"name": "Auto DJ", "clips": clips}]})
        return show, sources
