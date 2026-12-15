"""Direct DMX output over Art-Net, sACN (E1.31) or a USB DMX dongle.

This is an alternative to QLC+. Network backends send UDP packets; the USB
backends write one universe to an ENTTEC DMX USB Pro (or compatible) or an
ENTTEC Open DMX / plain FTDI RS-485 cable through pyserial.

The app addresses channels globally: channel 1..512 is universe 1, 513..1024
is universe 2, and so on. This module keeps one 512-byte buffer per universe
and sends every universe that has been written at a steady refresh rate, so
receivers that time out (most nodes hold for ~2-4 s) keep their output.

Packet layouts follow the Art-Net 4 ArtDmx spec, ANSI E1.31-2018 and the
ENTTEC DMX USB Pro API (label 6, "Output Only Send DMX Packet").
"""

from __future__ import annotations

import asyncio
import copy
import socket
import threading
import time
import uuid
from typing import Any

ARTNET_PORT = 6454
SACN_PORT = 5568
DMX_CHANNELS = 512
MAX_UNIVERSES = 4

NETWORK_BACKENDS = ("artnet", "sacn")
USB_BACKENDS = ("enttec_pro", "open_dmx")
BACKENDS = ("qlc",) + NETWORK_BACKENDS + USB_BACKENDS

# ENTTEC DMX USB Pro framing.
ENTTEC_PRO_START = 0x7E
ENTTEC_PRO_END = 0xE7
ENTTEC_PRO_LABEL_SEND_DMX = 6

# Open DMX / FTDI timing. DMX512 runs at 250 kbaud, 8N2: 11 bits per slot.
OPEN_DMX_BAUD = 250000
OPEN_DMX_SLOT_SEC = 11 / OPEN_DMX_BAUD  # 44 us
OPEN_DMX_BREAK_SEC = 0.0002  # spec minimum is 88 us
OPEN_DMX_MAB_SEC = 0.00002  # spec minimum is 8 us
FTDI_VENDOR_ID = 0x0403  # ENTTEC Open DMX and DMX USB Pro use FTDI chips
USB_RETRY_SEC = 2.0
# Shortest gap between two frames pushed by flush(). The engine runs at
# ~45 Hz but moves one frame onto each locked beat (at least 10 ms after the
# previous one), and that frame must go out at once.
FLUSH_MIN_GAP_SEC = 0.01

_BACKEND_ALIASES = {
    "e131": "sacn",
    "streamingacn": "sacn",
    "enttecpro": "enttec_pro",
    "dmxusbpro": "enttec_pro",
    "usbpro": "enttec_pro",
    "enttec": "enttec_pro",
    "opendmx": "open_dmx",
    "enttecopendmx": "open_dmx",
    "ftdi": "open_dmx",
}

DEFAULT_OUTPUT_CONFIG: dict[str, Any] = {
    # "qlc" keeps the existing QLC+ WebSocket bridge. "artnet" or "sacn" send
    # DMX straight to the network; "enttec_pro" (DMX USB Pro and compatibles)
    # or "open_dmx" (ENTTEC Open DMX / FTDI cable) drive a USB dongle. None of
    # these connect to QLC+ at all.
    "backend": "qlc",
    # GUESS: 40 Hz is a common console refresh rate and sits under the
    # ~44 Hz DMX512 maximum. The engine itself runs at ~45 Hz.
    "refresh_hz": 40.0,
    "artnet": {
        # GUESS: broadcast on the local subnet. Set the node's IP for unicast,
        # which most Art-Net 3/4 nodes prefer.
        "target_ip": "255.255.255.255",
        # App universe 1 maps to Art-Net port-address 0 + offset (QLC+'s
        # default mapping for its Art-Net plugin).
        "universe_offset": 0,
    },
    "sacn": {
        # Empty means multicast to 239.255.<hi>.<lo>; set an IP for unicast.
        "unicast_ip": "",
        # App universe 1 maps to sACN universe 1 + offset (sACN starts at 1).
        "universe_offset": 0,
        "priority": 100,
        "source_name": "Light Controller",
        # Interface IP for multicast; empty lets the OS choose.
        "bind_ip": "",
    },
    "usb": {
        # Serial port of the dongle, e.g. "COM3" on Windows or "/dev/ttyUSB0"
        # on Linux. Empty picks the first FTDI (ENTTEC) device found.
        "port": "",
        # A USB dongle drives one DMX line: which app universe (1..4) it gets.
        "universe": 1,
    },
}


def normalize_backend(value: Any) -> str:
    text = str(value or "qlc").strip().lower().replace("-", "").replace("_", "")
    text = text.replace(" ", "").replace(".", "")
    text = _BACKEND_ALIASES.get(text, text)
    return text if text in BACKENDS else "qlc"


def _check_ip(value: Any, allow_empty: bool) -> str:
    text = str(value or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ValueError("an IP address is required")
    try:
        socket.inet_aton(text)
    except OSError:
        raise ValueError(f"{text!r} is not an IPv4 address") from None
    if text.count(".") != 3:
        raise ValueError(f"{text!r} is not an IPv4 address")
    return text


def apply_output_settings(current: dict[str, Any] | None, edit: dict[str, Any]) -> dict[str, Any]:
    """Merge an output edit from the UI into the current output config.

    Only the fields the Settings > Output pane edits are taken; everything
    else (offsets, priority, protected channels...) is kept. Raises
    ValueError with a user-facing message on a bad field.
    """
    out = copy.deepcopy(current or DEFAULT_OUTPUT_CONFIG)
    if not isinstance(edit, dict):
        raise ValueError("output settings must be an object")
    if "backend" in edit:
        raw = str(edit.get("backend") or "")
        backend = normalize_backend(raw)
        if backend == "qlc" and raw.strip().lower() not in ("qlc", "qlc+", ""):
            raise ValueError(f"unknown output {raw!r}")
        out["backend"] = backend
    if "refresh_hz" in edit:
        try:
            hz = float(edit["refresh_hz"])
        except (TypeError, ValueError):
            raise ValueError("refresh rate must be a number") from None
        if not 1.0 <= hz <= 44.0:
            raise ValueError("refresh rate must be 1 to 44 Hz")
        out["refresh_hz"] = hz
    artnet = edit.get("artnet")
    if isinstance(artnet, dict) and "target_ip" in artnet:
        out.setdefault("artnet", {})["target_ip"] = _check_ip(artnet["target_ip"], allow_empty=False)
    sacn = edit.get("sacn")
    if isinstance(sacn, dict) and "unicast_ip" in sacn:
        out.setdefault("sacn", {})["unicast_ip"] = _check_ip(sacn["unicast_ip"], allow_empty=True)
    usb = edit.get("usb")
    if isinstance(usb, dict):
        usb_out = out.setdefault("usb", {})
        if "port" in usb:
            usb_out["port"] = str(usb.get("port") or "").strip()[:64]
        if "universe" in usb:
            usb_out["universe"] = clamp_usb_universe(usb["universe"])
    return out


def build_enttec_pro_packet(data: bytes | bytearray) -> bytes:
    """Wrap one universe in a DMX USB Pro "Output Only Send DMX" message.

    The payload is the DMX start code (0) followed by 512 slots.
    """
    slots = bytes(data[:DMX_CHANNELS]).ljust(DMX_CHANNELS, b"\x00")
    payload = b"\x00" + slots
    return (
        bytes(
            (
                ENTTEC_PRO_START,
                ENTTEC_PRO_LABEL_SEND_DMX,
                len(payload) & 0xFF,
                (len(payload) >> 8) & 0xFF,
            )
        )
        + payload
        + bytes((ENTTEC_PRO_END,))
    )


def build_open_dmx_frame(data: bytes | bytearray) -> bytes:
    """The bytes sent after the break: start code 0 plus 512 slots."""
    return b"\x00" + bytes(data[:DMX_CHANNELS]).ljust(DMX_CHANNELS, b"\x00")


def clamp_usb_universe(value: Any) -> int:
    try:
        universe = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, min(MAX_UNIVERSES, universe))


def _import_serial() -> Any:
    """pyserial is only needed for the USB backends, so import it lazily."""
    try:
        import serial  # type: ignore[import-not-found]
        import serial.tools.list_ports  # type: ignore[import-not-found]
    except ImportError:
        return None
    return serial


def find_usb_dmx_port(ports: list[Any]) -> str | None:
    """Pick a likely DMX dongle from serial.tools.list_ports.comports().

    FTDI devices whose description mentions DMX or ENTTEC come first, then
    any other FTDI device. Returns None when nothing matches.
    """
    ftdi = [p for p in ports if getattr(p, "vid", None) == FTDI_VENDOR_ID]

    def named(p: Any) -> bool:
        text = " ".join(
            str(getattr(p, attr, "") or "")
            for attr in ("description", "manufacturer", "product")
        ).lower()
        return "dmx" in text or "enttec" in text

    ftdi.sort(key=lambda p: (not named(p), str(p.device)))
    return str(ftdi[0].device) if ftdi else None


def build_artnet_dmx(port_address: int, sequence: int, data: bytes | bytearray) -> bytes:
    """Build an ArtDmx packet for a 15-bit port-address (0..32767)."""
    port_address = int(port_address) & 0x7FFF
    payload = bytes(data[:DMX_CHANNELS])
    if len(payload) % 2:
        payload += b"\x00"  # Length must be even.
    if len(payload) < 2:
        payload = payload.ljust(2, b"\x00")
    header = bytearray(b"Art-Net\x00")
    header += (0x5000).to_bytes(2, "little")  # OpDmx
    header += (14).to_bytes(2, "big")  # Protocol version 14
    header.append(int(sequence) & 0xFF)
    header.append(0)  # Physical port (informational)
    header.append(port_address & 0xFF)  # SubUni
    header.append((port_address >> 8) & 0x7F)  # Net
    header += len(payload).to_bytes(2, "big")
    return bytes(header) + payload


def build_sacn_data(
    universe: int,
    sequence: int,
    data: bytes | bytearray,
    cid: bytes,
    source_name: str = "Light Controller",
    priority: int = 100,
) -> bytes:
    """Build an E1.31 data packet (start code 0) for one universe (1..63999)."""
    if len(cid) != 16:
        raise ValueError("sACN CID must be 16 bytes")
    slots = bytes(data[:DMX_CHANNELS]).ljust(DMX_CHANNELS, b"\x00")
    prop_count = len(slots) + 1  # + start code
    total = 126 + len(slots)

    pkt = bytearray()
    # Root layer
    pkt += (0x0010).to_bytes(2, "big")  # Preamble size
    pkt += (0x0000).to_bytes(2, "big")  # Post-amble size
    pkt += b"ASC-E1.17\x00\x00\x00"
    pkt += (0x7000 | (total - 16)).to_bytes(2, "big")
    pkt += (0x00000004).to_bytes(4, "big")  # VECTOR_ROOT_E131_DATA
    pkt += cid
    # Framing layer
    pkt += (0x7000 | (total - 38)).to_bytes(2, "big")
    pkt += (0x00000002).to_bytes(4, "big")  # VECTOR_E131_DATA_PACKET
    name = source_name.encode("utf-8")[:63]
    pkt += name.ljust(64, b"\x00")
    pkt.append(max(0, min(200, int(priority))))
    pkt += (0).to_bytes(2, "big")  # Synchronization address (unused)
    pkt.append(int(sequence) & 0xFF)
    pkt.append(0)  # Options
    pkt += (int(universe) & 0xFFFF).to_bytes(2, "big")
    # DMP layer
    pkt += (0x7000 | (total - 115)).to_bytes(2, "big")
    pkt.append(0x02)  # VECTOR_DMP_SET_PROPERTY
    pkt.append(0xA1)  # Address & data type
    pkt += (0x0000).to_bytes(2, "big")  # First property address
    pkt += (0x0001).to_bytes(2, "big")  # Address increment
    pkt += prop_count.to_bytes(2, "big")
    pkt.append(0x00)  # DMX start code
    pkt += slots
    return bytes(pkt)


def sacn_multicast_ip(universe: int) -> str:
    universe = int(universe) & 0xFFFF
    return f"239.255.{universe >> 8}.{universe & 0xFF}"


class DirectDmxOutput:
    """Holds the outgoing DMX state and streams it over Art-Net or sACN."""

    def __init__(self) -> None:
        self.buffers: dict[int, bytearray] = {}
        self.sequence: dict[int, int] = {}
        self.cid: bytes = uuid.uuid4().bytes
        self.backend: str = "qlc"
        self.settings: dict[str, Any] = DEFAULT_OUTPUT_CONFIG
        self.sock: socket.socket | None = None
        self.packets_sent: int = 0
        self.last_error: str | None = None
        self.usb_port: str | None = None
        self.usb_connected: bool = False
        # flush() sends an engine frame as soon as it is built; the refresh
        # loop only fills gaps, so values are not re-sampled by a second clock.
        self._last_send_at: float = 0.0
        self._wake = threading.Event()

    @property
    def active(self) -> bool:
        return self.backend in NETWORK_BACKENDS or self.backend in USB_BACKENDS

    @property
    def is_usb(self) -> bool:
        return self.backend in USB_BACKENDS

    def usb_universe(self) -> int:
        return clamp_usb_universe((self.settings.get("usb") or {}).get("universe", 1))

    def usb_frame_data(self) -> bytes:
        """A snapshot of the universe the USB dongle outputs (512 bytes)."""
        buf = self.buffers.get(self.usb_universe())
        return bytes(buf) if buf is not None else bytes(DMX_CHANNELS)

    def configure(self, output_config: dict[str, Any] | None) -> None:
        cfg = output_config or {}
        self.backend = normalize_backend(cfg.get("backend"))
        self.settings = cfg

    def set_channel(self, global_channel: int, value: int) -> None:
        """Store one value; global channel 1..2048 (512 per universe)."""
        index = int(global_channel) - 1
        universe = index // DMX_CHANNELS + 1
        if index < 0 or universe > MAX_UNIVERSES:
            return
        buf = self.buffers.get(universe)
        if buf is None:
            buf = bytearray(DMX_CHANNELS)
            self.buffers[universe] = buf
        buf[index % DMX_CHANNELS] = max(0, min(255, int(value)))

    def _next_sequence(self, universe: int) -> int:
        seq = self.sequence.get(universe, 0)
        if self.backend == "artnet":
            # Art-Net reserves 0 for "sequencing disabled"; cycle 1..255.
            seq = seq % 255 + 1
        else:
            seq = (seq + 1) & 0xFF
        self.sequence[universe] = seq
        return seq

    def build_packets(self) -> list[tuple[bytes, tuple[str, int]]]:
        """Packets and destinations for every universe written so far."""
        packets: list[tuple[bytes, tuple[str, int]]] = []
        if self.backend not in NETWORK_BACKENDS:
            return packets
        for universe in sorted(self.buffers):
            data = self.buffers[universe]
            seq = self._next_sequence(universe)
            if self.backend == "artnet":
                art = self.settings.get("artnet") or {}
                port_address = universe - 1 + int(art.get("universe_offset", 0))
                target = str(art.get("target_ip") or "255.255.255.255")
                packets.append(
                    (build_artnet_dmx(port_address, seq, data), (target, ARTNET_PORT))
                )
            else:
                sc = self.settings.get("sacn") or {}
                sacn_universe = universe + int(sc.get("universe_offset", 0))
                target = str(sc.get("unicast_ip") or "") or sacn_multicast_ip(sacn_universe)
                packets.append(
                    (
                        build_sacn_data(
                            sacn_universe,
                            seq,
                            data,
                            self.cid,
                            str(sc.get("source_name") or "Light Controller"),
                            int(sc.get("priority", 100)),
                        ),
                        (target, SACN_PORT),
                    )
                )
        return packets

    def _open_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        if self.backend == "sacn":
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 8)
            bind_ip = str((self.settings.get("sacn") or {}).get("bind_ip") or "")
            if bind_ip:
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_IF,
                    socket.inet_aton(bind_ip),
                )
        sock.setblocking(False)
        return sock

    def flush(self) -> None:
        """Push the current buffers now (called right after each engine frame).

        Network backends send at once unless the last send was under
        FLUSH_MIN_GAP_SEC ago (the refresh loop then catches up). USB backends
        wake their writer thread, which still respects the line timing.
        """
        if self.is_usb:
            self._wake.set()
            return
        if self.backend not in NETWORK_BACKENDS:
            return
        if time.monotonic() - self._last_send_at >= FLUSH_MIN_GAP_SEC:
            self.send_once()

    def send_once(self) -> int:
        if self.backend not in NETWORK_BACKENDS:
            return 0
        self._last_send_at = time.monotonic()
        if self.sock is None:
            self.sock = self._open_socket()
        sent = 0
        for packet, dest in self.build_packets():
            try:
                self.sock.sendto(packet, dest)
                sent += 1
                self.last_error = None
            except OSError as exc:  # Network down, no route, buffer full.
                if str(exc) != self.last_error:
                    print(f"[DMX] {self.backend} send to {dest[0]} failed: {exc}")
                self.last_error = str(exc)
        self.packets_sent += sent
        return sent

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _log_usb_error(self, message: str) -> None:
        if message != self.last_error:
            print(f"[DMX] {self.backend}: {message}")
        self.last_error = message

    def _open_serial(self, serial_mod: Any) -> Any:
        port = str((self.settings.get("usb") or {}).get("port") or "").strip()
        if not port:
            found = find_usb_dmx_port(list(serial_mod.tools.list_ports.comports()))
            if found is None:
                raise OSError(
                    "no USB DMX dongle found; plug it in or set output.usb.port"
                )
            port = found
        if self.backend == "open_dmx":
            ser = serial_mod.Serial(
                port,
                baudrate=OPEN_DMX_BAUD,
                bytesize=serial_mod.EIGHTBITS,
                parity=serial_mod.PARITY_NONE,
                stopbits=serial_mod.STOPBITS_TWO,
                timeout=1,
                write_timeout=1,
            )
            try:
                ser.rts = False  # As OLA does for FTDI widgets.
            except Exception:
                pass
        else:
            # The Pro is a USB device; the baud rate is ignored by it.
            ser = serial_mod.Serial(port, baudrate=57600, timeout=1, write_timeout=1)
        self.usb_port = port
        return ser

    def _write_usb_frame(self, ser: Any) -> float:
        """Send one frame; returns the time the line stays busy with it."""
        data = self.usb_frame_data()
        if self.backend == "open_dmx":
            ser.break_condition = True
            time.sleep(OPEN_DMX_BREAK_SEC)
            ser.break_condition = False
            time.sleep(OPEN_DMX_MAB_SEC)
            frame = build_open_dmx_frame(data)
            ser.write(frame)
            ser.flush()
            # flush() can return while bytes still sit in the FTDI chip's
            # FIFO; the next break must not cut the frame short.
            return len(frame) * OPEN_DMX_SLOT_SEC + 0.001
        ser.write(build_enttec_pro_packet(data))
        ser.flush()
        return 0.0

    def _usb_loop(self, stop: threading.Event, interval: float) -> None:
        """Blocking writer for the USB backends; runs on its own thread."""
        serial_mod = _import_serial()
        if serial_mod is None:
            self._log_usb_error(
                "pyserial is not installed; run: python -m pip install pyserial"
            )
            return
        ser = None
        try:
            while not stop.is_set():
                if ser is None:
                    try:
                        ser = self._open_serial(serial_mod)
                    except (serial_mod.SerialException, OSError, ValueError) as exc:
                        self._log_usb_error(f"cannot open port: {exc}")
                        stop.wait(USB_RETRY_SEC)
                        continue
                    self.usb_connected = True
                    self.last_error = None
                    print(
                        f"[DMX] {self.backend} on {self.usb_port}, "
                        f"universe {self.usb_universe()}"
                    )
                started = time.perf_counter()
                try:
                    busy = self._write_usb_frame(ser)
                except (serial_mod.SerialException, OSError) as exc:
                    self._log_usb_error(f"write failed ({exc}); reconnecting")
                    self.usb_connected = False
                    try:
                        ser.close()
                    except Exception:
                        pass
                    ser = None
                    stop.wait(USB_RETRY_SEC)
                    continue
                self.packets_sent += 1
                # The line is busy with this frame; then wait for the next
                # engine frame (flush) or the refresh interval, whichever is
                # first, but never sooner than FLUSH_MIN_GAP_SEC.
                elapsed = time.perf_counter() - started
                stop.wait(max(0.001, max(busy, FLUSH_MIN_GAP_SEC) - elapsed))
                elapsed = time.perf_counter() - started
                self._wake.wait(max(0.0, interval - elapsed))
                self._wake.clear()
        finally:
            self.usb_connected = False
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass

    async def _run_usb(self, interval: float) -> None:
        stop = threading.Event()
        thread = threading.Thread(
            target=self._usb_loop, args=(stop, interval), name="usb-dmx", daemon=True
        )
        thread.start()
        try:
            await asyncio.Event().wait()
        finally:
            stop.set()
            thread.join(timeout=2.0)

    async def run_forever(self) -> None:
        hz = float(self.settings.get("refresh_hz", 40.0) or 40.0)
        interval = 1.0 / max(1.0, min(44.0, hz))
        print(f"[DMX] Direct {self.backend} output at {1.0 / interval:.0f} Hz")
        if self.is_usb:
            await self._run_usb(interval)
            return
        try:
            while True:
                # Keep-alive refresh: engine frames arrive through flush().
                if time.monotonic() - self._last_send_at >= interval * 0.9:
                    self.send_once()
                await asyncio.sleep(max(0.001, self._last_send_at + interval - time.monotonic()))
        finally:
            self.close()
