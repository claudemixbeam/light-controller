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


class FakePort:
    def __init__(self, device, vid=None, description="", manufacturer="", product=""):
        self.device = device
        self.vid = vid
        self.description = description
        self.manufacturer = manufacturer
        self.product = product


class FakeSerialPort:
    """Records what the USB writer does to the port."""

    def __init__(self, port, **kwargs):
        self.port = port
        self.kwargs = kwargs
        self.events = []
        self.closed = False
        self.fail_writes = False
        FakeSerialModule.opened.append(self)

    @property
    def break_condition(self):
        return False

    @break_condition.setter
    def break_condition(self, value):
        self.events.append(("break", bool(value)))

    @property
    def rts(self):
        return True

    @rts.setter
    def rts(self, value):
        self.events.append(("rts", bool(value)))

    def write(self, data):
        if self.fail_writes:
            raise FakeSerialModule.SerialException("device unplugged")
        self.events.append(("write", bytes(data)))
        return len(data)

    def flush(self):
        self.events.append(("flush", None))

    def close(self):
        self.closed = True


class FakeSerialModule:
    EIGHTBITS = 8
    PARITY_NONE = "N"
    STOPBITS_TWO = 2
    opened = []
    ports = []

    class SerialException(OSError):
        pass

    Serial = FakeSerialPort

    class tools:
        class list_ports:
            @staticmethod
            def comports():
                return list(FakeSerialModule.ports)


class UsbPacketTests(unittest.TestCase):
    def test_backend_names(self):
        self.assertEqual(normalize_backend("enttec_pro"), "enttec_pro")
        self.assertEqual(normalize_backend("DMX USB Pro"), "enttec_pro")
        self.assertEqual(normalize_backend("ENTTEC"), "enttec_pro")
        self.assertEqual(normalize_backend("open_dmx"), "open_dmx")
        self.assertEqual(normalize_backend("Open-DMX"), "open_dmx")
        self.assertEqual(normalize_backend("E1.31"), "sacn")

    def test_enttec_pro_packet(self):
        data = bytearray(512)
        data[0] = 11
        data[511] = 22
        pkt = dmx_output.build_enttec_pro_packet(data)
        self.assertEqual(len(pkt), 4 + 513 + 1)
        self.assertEqual(pkt[0], 0x7E)
        self.assertEqual(pkt[1], 6)  # Output Only Send DMX Packet
        self.assertEqual(pkt[2] | (pkt[3] << 8), 513)
        self.assertEqual(pkt[4], 0)  # DMX start code
        self.assertEqual(pkt[5], 11)  # channel 1
        self.assertEqual(pkt[516], 22)  # channel 512
        self.assertEqual(pkt[-1], 0xE7)

    def test_short_data_is_padded(self):
        pkt = dmx_output.build_enttec_pro_packet(b"\x05")
        self.assertEqual(len(pkt), 518)
        self.assertEqual(pkt[5], 5)
        frame = dmx_output.build_open_dmx_frame(b"\x07")
        self.assertEqual(len(frame), 513)
        self.assertEqual(frame[:2], b"\x00\x07")

    def test_find_port_prefers_named_ftdi(self):
        ports = [
            FakePort("COM1", vid=0x1234, description="Bluetooth"),
            FakePort("COM4", vid=0x0403, description="USB Serial Port"),
            FakePort("COM7", vid=0x0403, description="DMX USB PRO"),
        ]
        self.assertEqual(dmx_output.find_usb_dmx_port(ports), "COM7")
        self.assertEqual(dmx_output.find_usb_dmx_port(ports[:2]), "COM4")
        self.assertIsNone(dmx_output.find_usb_dmx_port(ports[:1]))

    def test_usb_universe_selection(self):
        out = DirectDmxOutput()
        out.configure({"backend": "enttec_pro", "usb": {"universe": 2}})
        self.assertTrue(out.active)
        self.assertTrue(out.is_usb)
        self.assertEqual(out.build_packets(), [])  # no UDP for USB
        self.assertEqual(out.send_once(), 0)
        self.assertEqual(out.usb_frame_data(), bytes(512))
        out.set_channel(1, 9)  # universe 1: not output
        out.set_channel(513, 200)  # universe 2, channel 1
        frame = out.usb_frame_data()
        self.assertEqual(len(frame), 512)
        self.assertEqual(frame[0], 200)
        for bad, expected in (("x", 1), (0, 1), (9, 4), (None, 1)):
            out.configure({"backend": "open_dmx", "usb": {"universe": bad}})
            self.assertEqual(out.usb_universe(), expected)


class UsbWriterTests(unittest.TestCase):
    def setUp(self):
        FakeSerialModule.opened = []
        FakeSerialModule.ports = []
        self._orig_import = dmx_output._import_serial
        self._orig_retry = dmx_output.USB_RETRY_SEC
        dmx_output._import_serial = lambda: FakeSerialModule
        dmx_output.USB_RETRY_SEC = 0.01

    def tearDown(self):
        dmx_output._import_serial = self._orig_import
        dmx_output.USB_RETRY_SEC = self._orig_retry

    def run_loop(self, out, seconds=0.15, before_stop=None):
        import threading
        import time

        stop = threading.Event()
        thread = threading.Thread(target=out._usb_loop, args=(stop, 0.025))
        thread.start()
        time.sleep(seconds)
        if before_stop:
            before_stop()
            time.sleep(seconds)
        stop.set()
        thread.join(timeout=2.0)
        self.assertFalse(thread.is_alive())

    def test_enttec_pro_writes_packets(self):
        out = DirectDmxOutput()
        out.configure({"backend": "enttec_pro", "usb": {"port": "COM3"}})
        out.set_channel(1, 255)
        self.run_loop(out)
        port = FakeSerialModule.opened[0]
        self.assertEqual(port.port, "COM3")
        writes = [e[1] for e in port.events if e[0] == "write"]
        self.assertGreaterEqual(len(writes), 3)
        self.assertEqual(writes[0][:6], bytes((0x7E, 6, 0x01, 0x02, 0x00, 255)))
        self.assertNotIn(("break", True), port.events)
        self.assertTrue(port.closed)
        self.assertFalse(out.usb_connected)

    def test_open_dmx_break_then_frame(self):
        out = DirectDmxOutput()
        out.configure({"backend": "open_dmx", "usb": {"port": "/dev/ttyUSB0"}})
        out.set_channel(3, 42)
        self.run_loop(out)
        port = FakeSerialModule.opened[0]
        self.assertEqual(port.kwargs["baudrate"], 250000)
        self.assertEqual(port.kwargs["stopbits"], 2)
        self.assertEqual(port.events[0], ("rts", False))
        seq = [e for e in port.events if e[0] != "flush"][1:4]
        self.assertEqual(seq[0], ("break", True))
        self.assertEqual(seq[1], ("break", False))
        self.assertEqual(seq[2][0], "write")
        frame = seq[2][1]
        self.assertEqual(len(frame), 513)
        self.assertEqual(frame[0], 0)
        self.assertEqual(frame[3], 42)

    def test_auto_port_and_missing_dongle(self):
        out = DirectDmxOutput()
        out.configure({"backend": "enttec_pro"})
        self.run_loop(out, seconds=0.05)
        self.assertEqual(FakeSerialModule.opened, [])
        self.assertIn("no USB DMX dongle", out.last_error)
        FakeSerialModule.ports = [FakePort("COM9", vid=0x0403, description="DMX")]
        self.run_loop(out, seconds=0.05)
        self.assertEqual(FakeSerialModule.opened[0].port, "COM9")

    def test_reconnects_after_write_failure(self):
        out = DirectDmxOutput()
        out.configure({"backend": "enttec_pro", "usb": {"port": "COM3"}})

        def unplug():
            FakeSerialModule.opened[0].fail_writes = True

        self.run_loop(out, seconds=0.08, before_stop=unplug)
        self.assertTrue(FakeSerialModule.opened[0].closed)
        self.assertGreaterEqual(len(FakeSerialModule.opened), 2)
        self.assertTrue(
            any(e[0] == "write" for e in FakeSerialModule.opened[1].events)
        )

    def test_missing_pyserial_is_reported(self):
        dmx_output._import_serial = lambda: None
        out = DirectDmxOutput()
        out.configure({"backend": "open_dmx"})
        self.run_loop(out, seconds=0.02)
        self.assertIn("pyserial", out.last_error)

    def test_run_forever_usb_can_be_cancelled(self):
        async def run():
            out = DirectDmxOutput()
            out.configure({"backend": "enttec_pro", "usb": {"port": "COM3"}})
            task = asyncio.create_task(out.run_forever())
            await asyncio.sleep(0.1)
            self.assertTrue(out.usb_connected)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(out.usb_connected)
            self.assertTrue(FakeSerialModule.opened[0].closed)

        asyncio.run(run())

if __name__ == "__main__":
    unittest.main()
