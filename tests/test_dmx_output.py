import asyncio
import socket
import unittest

import dmx_output
from dmx_output import (
    DirectDmxOutput,
    build_artnet_dmx,
    build_sacn_data,
    normalize_backend,
    sacn_multicast_ip,
)


class ArtNetPacketTests(unittest.TestCase):
    def test_header_and_payload(self):
        data = bytes(range(10))
        pkt = build_artnet_dmx(0x1234, 7, data)
        self.assertEqual(pkt[:8], b"Art-Net\x00")
        self.assertEqual(pkt[8:10], b"\x00\x50")  # OpDmx, little-endian
        self.assertEqual(pkt[10:12], b"\x00\x0e")  # Protocol 14
        self.assertEqual(pkt[12], 7)  # Sequence
        self.assertEqual(pkt[14], 0x34)  # SubUni
        self.assertEqual(pkt[15], 0x12)  # Net
        self.assertEqual(int.from_bytes(pkt[16:18], "big"), 10)
        self.assertEqual(pkt[18:], data)

    def test_odd_length_is_padded(self):
        pkt = build_artnet_dmx(0, 1, b"\x01\x02\x03")
        self.assertEqual(int.from_bytes(pkt[16:18], "big"), 4)
        self.assertEqual(pkt[18:], b"\x01\x02\x03\x00")

    def test_full_universe(self):
        pkt = build_artnet_dmx(0, 1, bytearray(512))
        self.assertEqual(len(pkt), 18 + 512)


class SacnPacketTests(unittest.TestCase):
    def test_layout(self):
        cid = bytes(range(16))
        data = bytearray(512)
        data[0] = 255
        data[511] = 9
        pkt = build_sacn_data(3, 42, data, cid, "Rig", 150)
        self.assertEqual(len(pkt), 638)
        self.assertEqual(pkt[0:4], b"\x00\x10\x00\x00")
        self.assertEqual(pkt[4:16], b"ASC-E1.17\x00\x00\x00")
        self.assertEqual(int.from_bytes(pkt[16:18], "big"), 0x7000 | 622)
        self.assertEqual(pkt[18:22], b"\x00\x00\x00\x04")
        self.assertEqual(pkt[22:38], cid)
        self.assertEqual(int.from_bytes(pkt[38:40], "big"), 0x7000 | 600)
        self.assertEqual(pkt[40:44], b"\x00\x00\x00\x02")
        self.assertEqual(pkt[44:47], b"Rig")
        self.assertEqual(pkt[108], 150)  # Priority
        self.assertEqual(pkt[111], 42)  # Sequence
        self.assertEqual(int.from_bytes(pkt[113:115], "big"), 3)  # Universe
        self.assertEqual(int.from_bytes(pkt[115:117], "big"), 0x7000 | 523)
        self.assertEqual(pkt[117], 0x02)
        self.assertEqual(pkt[118], 0xA1)
        self.assertEqual(int.from_bytes(pkt[123:125], "big"), 513)
        self.assertEqual(pkt[125], 0)  # Start code
        self.assertEqual(pkt[126], 255)
        self.assertEqual(pkt[637], 9)

    def test_multicast_address(self):
        self.assertEqual(sacn_multicast_ip(1), "239.255.0.1")
        self.assertEqual(sacn_multicast_ip(258), "239.255.1.2")

    def test_bad_cid(self):
        with self.assertRaises(ValueError):
            build_sacn_data(1, 0, b"", b"short")


class DirectOutputTests(unittest.TestCase):
    def test_backend_names(self):
        self.assertEqual(normalize_backend(None), "qlc")
        self.assertEqual(normalize_backend("Art-Net"), "artnet")
        self.assertEqual(normalize_backend("E1.31".replace(".", "")), "sacn")
        self.assertEqual(normalize_backend("sACN"), "sacn")
        self.assertEqual(normalize_backend("bogus"), "qlc")

    def test_qlc_backend_is_inactive(self):
        out = DirectDmxOutput()
        out.configure({"backend": "qlc"})
        out.set_channel(1, 255)
        self.assertFalse(out.active)
        self.assertEqual(out.build_packets(), [])
        self.assertEqual(out.send_once(), 0)

    def test_global_channels_map_to_universes(self):
        out = DirectDmxOutput()
        out.set_channel(1, 10)
        out.set_channel(512, 20)
        out.set_channel(513, 30)
        out.set_channel(2048, 40)
        out.set_channel(0, 99)  # ignored
        out.set_channel(2049, 99)  # ignored
        out.set_channel(5, 999)  # clamped
        self.assertEqual(sorted(out.buffers), [1, 2, 4])
        self.assertEqual(out.buffers[1][0], 10)
        self.assertEqual(out.buffers[1][511], 20)
        self.assertEqual(out.buffers[1][4], 255)
        self.assertEqual(out.buffers[2][0], 30)
        self.assertEqual(out.buffers[4][511], 40)

    def test_artnet_packets_and_offsets(self):
        out = DirectDmxOutput()
        out.configure(
            {"backend": "artnet", "artnet": {"target_ip": "10.0.0.5", "universe_offset": 16}}
        )
        out.set_channel(513, 77)
        packets = out.build_packets()
        self.assertEqual(len(packets), 1)
        pkt, dest = packets[0]
        self.assertEqual(dest, ("10.0.0.5", 6454))
        self.assertEqual(pkt[14], 17)  # universe 2 -> 1 + 16
        self.assertEqual(pkt[12], 1)  # first sequence
        self.assertEqual(pkt[18], 77)

    def test_artnet_sequence_skips_zero(self):
        out = DirectDmxOutput()
        out.configure({"backend": "artnet"})
        out.set_channel(1, 1)
        seqs = [out.build_packets()[0][0][12] for _ in range(300)]
        self.assertNotIn(0, seqs)
        self.assertEqual(seqs[254], 255)
        self.assertEqual(seqs[255], 1)

    def test_sacn_multicast_and_unicast(self):
        out = DirectDmxOutput()
        out.configure({"backend": "sacn", "sacn": {"universe_offset": 0}})
        out.set_channel(1, 5)
        pkt, dest = out.build_packets()[0]
        self.assertEqual(dest, ("239.255.0.1", 5568))
        self.assertEqual(pkt[126], 5)
        out.configure({"backend": "sacn", "sacn": {"unicast_ip": "192.168.1.9"}})
        self.assertEqual(out.build_packets()[0][1], ("192.168.1.9", 5568))

    def test_sends_over_udp_loopback(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(2.0)
        port = rx.getsockname()[1]
        old = dmx_output.ARTNET_PORT
        dmx_output.ARTNET_PORT = port
        try:
            out = DirectDmxOutput()
            out.configure({"backend": "artnet", "artnet": {"target_ip": "127.0.0.1"}})
            out.set_channel(3, 128)
            self.assertEqual(out.send_once(), 1)
            pkt, _ = rx.recvfrom(1024)
            self.assertEqual(pkt[:8], b"Art-Net\x00")
            self.assertEqual(pkt[18 + 2], 128)
            out.close()
        finally:
            dmx_output.ARTNET_PORT = old
            rx.close()

    def test_run_forever_can_be_cancelled(self):
        async def run():
            out = DirectDmxOutput()
            out.configure({"backend": "artnet", "artnet": {"target_ip": "127.0.0.1"}})
            task = asyncio.create_task(out.run_forever())
            await asyncio.sleep(0.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertIsNone(out.sock)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
