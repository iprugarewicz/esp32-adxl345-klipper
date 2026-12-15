# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic protocol and clock tests; require neither a printer nor pyserial."""
import importlib.util
import pathlib
import random
import re
import struct
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

diag = load("receive_adxl", "tools/receive_adxl.py")
adapter = load("esp32_accel", "klipper/esp32_accel.py")

def frame(seq=0, flags=0, t_us=1234567, values=((-1, 2, -3), (4, -5, 6))):
    packet = adapter.HEADER.pack(adapter.MAGIC, seq, t_us, len(values), flags)
    packet += b"".join(struct.pack("<hhh", *x) for x in values)
    return packet + struct.pack("<I", zlib.crc32(packet))

class FrameTests(unittest.TestCase):
    def test_fragmentation(self):
        for cls in (diag.Parser, adapter.FrameParser):
            with self.subTest(parser=cls.__name__):
                p = cls()
                f = frame()
                self.assertEqual(p.feed(b"boot" + f[:7]), [])
                self.assertEqual(p.feed(f[7:]),
                                 [(0, 1234567, 0, [(-1, 2, -3), (4, -5, 6)])])

    def test_corruption_and_resync(self):
        for cls in (diag.Parser, adapter.FrameParser):
            p = cls()
            bad = bytearray(frame(0))
            bad[-1] ^= 1
            self.assertEqual(p.feed(bad + frame(2))[0][0], 2)
            self.assertEqual(p.crc_errors, 1)

    def test_gap_and_fifo_rejected(self):
        d = adapter.CaptureData()
        d.ingest(frame(4, flags=1), 5.)
        with self.assertRaises(ValueError):
            d.verify_transport()

    def test_rate_fit_and_scale(self):
        rng = random.Random(4)
        d = adapter.CaptureData()
        rate = 3186.78
        t0, offset = 51., 123.456
        for i in range(1000):
            seq = 16 * i
            t = t0 + seq / rate + rng.uniform(-.00015, .00015)
            rx = t0 + (seq + 15) / rate + offset + .0015 + rng.uniform(0., .01)
            d.ingest(frame(seq, t_us=round(t * 1e6), values=((1, -3, 257),) * 16),
                     rx)
        zero, period, residual = d.estimate_timebase(3200)
        self.assertAlmostEqual(1 / period, rate, delta=.2)
        self.assertAlmostEqual(zero, t0 + offset, delta=.003)
        self.assertLess(residual, .001)
        self.assertEqual(d.count, 16000)

        class Sensor:
            axes_map = list(enumerate(adapter.SCALES))
        class Worker:
            data = d

        q = adapter.ESP32Query.__new__(adapter.ESP32Query)
        q.sensor, q.worker = Sensor(), Worker()
        q.finished, q.samples = True, None
        q.first, q.end, q.sample_time_zero, q.period = 8, 24, zero, period
        self.assertEqual(len(q.get_samples()), 16)
        self.assertAlmostEqual(q.get_samples()[0][1], adapter.SCALES[0])
        self.assertAlmostEqual(q.get_samples()[0][2], -3 * adapter.SCALES[1])

    def test_custom_gcode_names(self):
        # Klipper's extended G-Code tokenizer splits embedded digits.
        args_r = re.compile(r'([A-Z_]+|[A-Z*])')
        for name in ("ESP_ACCEL_QUERY", "ESP_ACCEL_STOP"):
            self.assertEqual("".join(args_r.split(name)[:3]).strip(), name)
            source = (ROOT / "klipper/esp32_accel.py").read_text()
            self.assertIn('register_command("' + name + '"', source)

if __name__ == "__main__":
    unittest.main()
