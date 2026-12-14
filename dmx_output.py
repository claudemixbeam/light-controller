"""Direct DMX output over Art-Net or sACN (E1.31), as an alternative to QLC+.

The app addresses channels globally: channel 1..512 is universe 1, 513..1024
is universe 2, and so on. This module keeps one 512-byte buffer per universe
and sends every universe that has been written at a steady refresh rate, so
receivers that time out (most nodes hold for ~2-4 s) keep their output.

Packet layouts follow the Art-Net 4 ArtDmx spec and ANSI E1.31-2018.
"""

from __future__ import annotations

import asyncio
import socket
import uuid
from typing import Any

ARTNET_PORT = 6454
SACN_PORT = 5568
DMX_CHANNELS = 512
MAX_UNIVERSES = 4

BACKENDS = ("qlc", "artnet", "sacn")

DEFAULT_OUTPUT_CONFIG: dict[str, Any] = {
    # "qlc" keeps the existing QLC+ WebSocket bridge. "artnet" or "sacn" send
    # DMX straight to the network and do not connect to QLC+ at all.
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
}


def normalize_backend(value: Any) -> str:
    text = str(value or "qlc").strip().lower().replace("-", "").replace("_", "")
    if text in ("e131", "streamingacn"):
        text = "sacn"
    return text if text in BACKENDS else "qlc"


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

    @property
    def active(self) -> bool:
        return self.backend in ("artnet", "sacn")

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
        if not self.active:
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

    def send_once(self) -> int:
        if not self.active:
            return 0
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

    async def run_forever(self) -> None:
        hz = float(self.settings.get("refresh_hz", 40.0) or 40.0)
        interval = 1.0 / max(1.0, min(44.0, hz))
        print(f"[DMX] Direct {self.backend} output at {1.0 / interval:.0f} Hz")
        try:
            while True:
                self.send_once()
                await asyncio.sleep(interval)
        finally:
            self.close()
