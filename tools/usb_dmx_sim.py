"""Simulate a USB DMX dongle and check what the app would send to it.

Runs the real engine (sound look, current config/config.json rig) and the
real USB writer from dmx_output.py, but the serial port is a fake (or, with
--pty on Linux/macOS, a real pseudo-terminal opened through pyserial). Every
byte written is decoded back into DMX frames and compared with what the
engine produced, fixture by fixture.

    python tools/usb_dmx_sim.py                       # ENTTEC DMX USB Pro, universe 1
    python tools/usb_dmx_sim.py --backend open_dmx    # ENTTEC Open DMX (break + 513 bytes)
    python tools/usb_dmx_sim.py --universe 2
    python tools/usb_dmx_sim.py --pty                 # real pyserial on a pty (POSIX)

No dongle, QLC+ or sound card needed.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dmx_output  # noqa: E402


class FakeSerialModule:
    """Just enough of pyserial for dmx_output's USB writer."""

    EIGHTBITS = 8
    PARITY_NONE = "N"
    STOPBITS_TWO = 2

    class SerialException(OSError):
        pass

    class tools:  # noqa: N801 - mirrors serial.tools
        class list_ports:  # noqa: N801
            @staticmethod
            def comports():
                return []

    def __init__(self) -> None:
        self.events: list[tuple[float, str, bytes | bool]] = []
        self.lock = threading.Lock()
        module = self

        class Serial:
            def __init__(self, port, **kwargs):
                self.port = port
                self.kwargs = kwargs
                self.rts = True
                module.opened = (port, kwargs)

            @property
            def break_condition(self):
                return False

            @break_condition.setter
            def break_condition(self, value):
                with module.lock:
                    module.events.append((time.perf_counter(), "break", bool(value)))

            def write(self, data):
                with module.lock:
                    module.events.append((time.perf_counter(), "write", bytes(data)))
                return len(data)

            def flush(self):
                pass

            def close(self):
                pass

        self.Serial = Serial
        self.opened = None


def decode_enttec(stream: bytes) -> tuple[list[bytes], int]:
    """Split a DMX USB Pro byte stream into 512-slot frames; returns (frames, bad)."""
    frames, bad, i = [], 0, 0
    while i + 4 <= len(stream):
        if stream[i] != dmx_output.ENTTEC_PRO_START:
            bad += 1
            i += 1
            continue
        label = stream[i + 1]
        length = stream[i + 2] | (stream[i + 3] << 8)
        end = i + 4 + length
        if end >= len(stream):
            break
        if label != dmx_output.ENTTEC_PRO_LABEL_SEND_DMX or stream[end] != dmx_output.ENTTEC_PRO_END:
            bad += 1
            i += 1
            continue
        payload = stream[i + 4:end]
        if length != 513 or payload[0] != 0:
            bad += 1
        else:
            frames.append(payload[1:])
        i = end + 1
    return frames, bad


def decode_open_dmx(events) -> tuple[list[bytes], int, list[float]]:
    """Frames that follow a break on/off pair; returns (frames, bad, break lengths)."""
    frames, bad, breaks = [], 0, []
    break_on_at = None
    saw_break = False
    for at, kind, value in events:
        if kind == "break":
            if value:
                break_on_at = at
            elif break_on_at is not None:
                breaks.append(at - break_on_at)
                saw_break = True
            continue
        if not saw_break or len(value) != 513 or value[0] != 0:
            bad += 1
        else:
            frames.append(value[1:])
        saw_break = False
    return frames, bad, breaks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backend", choices=dmx_output.USB_BACKENDS, default="enttec_pro")
    parser.add_argument("--universe", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--pty", action="store_true", help="real pyserial on a pseudo-terminal (POSIX, enttec_pro only)")
    args = parser.parse_args()

    os.chdir(ROOT)
    import app  # noqa: E402 - heavy import, after argument parsing

    fake = FakeSerialModule()
    master = None
    port = "SIM"
    if args.pty:
        if os.name != "posix" or args.backend != "enttec_pro":
            print("--pty needs Linux/macOS and --backend enttec_pro")
            return 2
        import tty
        master, slave = os.openpty()
        tty.setraw(slave)  # no newline translation: bytes go through untouched
        port = os.ttyname(slave)
        os.set_blocking(master, False)
    else:
        dmx_output._import_serial = lambda: fake

    out = app.direct_output
    out.configure({
        "backend": args.backend,
        "refresh_hz": 40.0,
        "usb": {"port": port, "universe": args.universe},
    })

    state = app.state
    state.audio_enabled = True
    expected: dict[int, int] = {}
    stop = threading.Event()
    writer = threading.Thread(target=out._usb_loop, args=(stop, 1.0 / 40.0), daemon=True)
    writer.start()
    received = bytearray()

    t0 = time.perf_counter()
    frame = 0
    while time.perf_counter() - t0 < args.seconds:
        t = frame / 45.0
        state.bass = 0.45 + 0.35 * math.sin(t * 5.0)
        state.mid = 0.35 + 0.25 * math.sin(t * 2.3)
        state.high = 0.25 + 0.2 * math.sin(t * 7.1)
        state.beat = 1.0 if frame % 22 == 0 else state.beat * 0.8
        state.presence = 0.9
        updates = app.build_engine_updates(100.0 + t, t * 1.2)
        for channel, value in updates:
            out.set_channel(channel, value)
            expected[channel] = value
        out.flush()
        if master is not None:
            try:
                received += os.read(master, 65536)
            except BlockingIOError:
                pass
        frame += 1
        time.sleep(1.0 / 45.0)
    time.sleep(0.1)
    stop.set()
    writer.join(timeout=2.0)
    elapsed = time.perf_counter() - t0

    if master is not None:
        while True:
            try:
                chunk = os.read(master, 65536)
            except (BlockingIOError, OSError):
                break
            if not chunk:
                break
            received += chunk
        frames, bad = decode_enttec(bytes(received))
        breaks: list[float] = []
        wire_bytes = len(received)
    elif args.backend == "enttec_pro":
        stream = b"".join(v for _, k, v in fake.events if k == "write")
        frames, bad = decode_enttec(stream)
        breaks = []
        wire_bytes = len(stream)
    else:
        frames, bad, breaks = decode_open_dmx(fake.events)
        wire_bytes = sum(len(v) for _, k, v in fake.events if k == "write")

    print(f"Backend {args.backend} on {port} -> app universe {args.universe}")
    if fake.opened:
        print(f"  port opened with {fake.opened[1]}")
    print(f"  engine frames: {frame}, dongle frames: {len(frames)} ({len(frames) / elapsed:.1f}/s), "
          f"bad: {bad}, bytes: {wire_bytes}")
    if breaks:
        print(f"  break length: min {min(breaks) * 1e6:.0f} us, max {max(breaks) * 1e6:.0f} us (spec >= 88 us)")
    if not frames:
        print("  NO FRAMES DECODED")
        return 1

    last = frames[-1]
    base = (args.universe - 1) * 512
    ok = off = 0
    wrong: list[str] = []
    for fx in state.fixtures:
        width = app.fixture_channel_width(fx.get("mode"))
        if int(fx.get("universe", 1)) != args.universe:
            off += 1
            continue
        start = base + int(fx["start_addr"])
        mismatch = [
            f"ch{ch - base}: sent {last[ch - base - 1]} want {expected[ch]}"
            for ch in range(start, start + width)
            if ch in expected and last[ch - base - 1] != expected[ch]
        ]
        if mismatch:
            wrong.append(f"{fx.get('label')}: " + ", ".join(mismatch[:4]))
        else:
            ok += 1
    print(f"  fixtures on this universe: {ok} match the engine, {len(wrong)} differ")
    for line in wrong[:10]:
        print(f"    {line}")
    if off:
        print(f"  {off} fixtures are on other universes: one dongle outputs one universe, "
              "so those get nothing from it")
    return 0 if not wrong and not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
