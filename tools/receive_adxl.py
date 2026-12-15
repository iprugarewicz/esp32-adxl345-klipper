#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage-one USB/FIFO test. Does not interact with printer or move axes."""
import argparse
import csv
import struct
import time
import zlib

MAGIC = b"AXD1"
HEADER = struct.Struct("<4sIQHH")
SAMPLE = struct.Struct("<hhh")
CRC = struct.Struct("<I")

class Parser:
    def __init__(self):
        self.buf = bytearray()
        self.crc_errors = 0
        self.invalid_headers = 0
        self.discarded = 0

    def feed(self, chunk):
        self.buf.extend(chunk)
        frames = []
        while True:
            i = self.buf.find(MAGIC)
            if i < 0:
                keep = min(3, len(self.buf))
                self.discarded += len(self.buf) - keep
                del self.buf[:len(self.buf) - keep]
                break
            if i:
                self.discarded += i
                del self.buf[:i]
            if len(self.buf) < HEADER.size:
                break
            _, seq, t_us, count, flags = HEADER.unpack_from(self.buf)
            if not 1 <= count <= 32:
                self.invalid_headers += 1
                del self.buf[0]
                continue
            end = HEADER.size + count * SAMPLE.size
            if len(self.buf) < end + CRC.size:
                break
            expected, = CRC.unpack_from(self.buf, end)
            if zlib.crc32(self.buf[:end]) != expected:
                self.crc_errors += 1
                del self.buf[0]
                continue
            samples = list(SAMPLE.iter_unpack(self.buf[HEADER.size:end]))
            frames.append((seq, t_us, flags, samples))
            del self.buf[:end + CRC.size]
        return frames

def main():
    import serial
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("port", help="exact device path from /dev/serial/by-id/")
    p.add_argument("--seconds", type=float, default=10)
    p.add_argument("--csv", help="optional diagnostic raw CSV, Klipper-style mm/s^2")
    args = p.parse_args()
    if args.seconds <= 0 or args.seconds > 120:
        p.error("--seconds must be between 0 and 120")
    parser = Parser()
    records = []
    first = last = None
    samples = packets = gaps = fifo_flags = overlaps = 0
    expected_seq = None
    wall_begin = wall_end = None
    with serial.Serial(args.port, 115200, timeout=0.10, write_timeout=1) as ser:
        # Stop any previous capture and discard its residual bytes.
        ser.write(b"T")
        time.sleep(0.25)
        ser.reset_input_buffer()
        ser.write(b"S")
        ser.flush()
        command_time = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                if wall_begin is None:
                    if now - command_time > 4:
                        raise SystemExit("ERROR: no valid AXD1 frame in 4 s; check firmware, port and CDC.")
                elif now >= wall_begin + args.seconds:
                    break
                chunk = ser.read(4096)
                for seq, t_us, flags, values in parser.feed(chunk):
                    if wall_begin is None:
                        wall_begin = time.monotonic()
                        first = (seq, t_us)
                        expected_seq = 0
                    if seq > expected_seq:
                        gaps += seq - expected_seq
                    elif seq < expected_seq:
                        overlaps += expected_seq - seq
                    expected_seq = seq + len(values)
                    last = (seq, t_us)
                    packets += 1
                    samples += len(values)
                    fifo_flags += bool(flags & 1)
                    if args.csv:
                        records.extend((seq + i, *v) for i, v in enumerate(values))
            wall_end = time.monotonic()
        finally:
            ser.write(b"T")
            ser.flush()

    dt = (last[1] - first[1]) / 1e6
    measured_rate = (last[0] - first[0]) / dt if dt > 0 else 0
    print(f"Host capture duration:       {wall_end-wall_begin:.3f} s")
    print(f"Frames received:             {packets}")
    print(f"Samples received:            {samples}")
    print(f"Rate estimated by MCU time:  {measured_rate:.2f} Hz")
    print(f"Transport sequence gaps:     {gaps}")
    print(f"Sequence overlaps:           {overlaps}")
    print(f"CRC errors:                  {parser.crc_errors}")
    print(f"Invalid frame headers:       {parser.invalid_headers}")
    print(f"FIFO full/overrun flags:     {fifo_flags}")
    print(f"Non-frame bytes discarded:   {parser.discarded}")
    ok = (samples > 0 and 2880 <= measured_rate <= 3520
          and not (gaps or overlaps or parser.crc_errors or parser.invalid_headers or fifo_flags))
    print("RESULT: PASS (initial diagnostic)" if ok else "RESULT: FAIL / investigate before calibration")
    if args.csv and measured_rate > 0:
        # Uniform grid inferred from device timestamps and sequence numbers.
        # This is diagnostic only; not a synchronized printer capture.
        scale = 0.0039 * 9806.65
        with open(args.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["#time", "accel_x", "accel_y", "accel_z"])
            for seq, x, y, z in records:
                w.writerow([f"{(seq-first[0])/measured_rate:.9f}",
                            f"{x*scale:.4f}", f"{y*scale:.4f}", f"{z*scale:.4f}"])
        print(f"Diagnostic CSV: {args.csv}")
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
