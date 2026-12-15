# ESP32-C6 ADXL345 USB adapter for Klipper
# SPDX-License-Identifier: GPL-3.0-or-later
"""External Klipper accelerometer using the AXD1 firmware protocol.

The USB device is opened only for a measurement. No changes to Klipper's
tracked files are needed. This is not a Klipper MCU or exact clocksync.
Device timestamps and packet arrival times estimate alignment to print time.
"""
import array
import logging
import math
import multiprocessing
import os
import struct
import threading
import time
import zlib

MAGIC = b"AXD1"
HEADER = struct.Struct("<4sIQHH")
SAMPLE = struct.Struct("<hhh")
CRC = struct.Struct("<I")
# Nominal ADXL345 full-resolution scaling, matching Klipper's ADXL345
# conversion. Acceleration is expressed in mm/s^2.
SCALES = (0.003774 * 9806.65, 0.003774 * 9806.65, 0.003906 * 9806.65)


class FrameParser:
    """Parse little-endian AXD1 frames with CRC32 and resynchronization."""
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
                discard = len(self.buf) - keep
                self.discarded += discard
                del self.buf[:discard]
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


class CaptureData:
    """Transport accounting and compact raw sample storage."""
    def __init__(self):
        self.parser = FrameParser()
        self.raw = array.array("h")
        self.anchors = []
        self.expected_seq = 0
        self.gaps = 0
        self.overlaps = 0
        self.fifo_flags = 0
        self.unknown_flags = 0

    @property
    def count(self):
        return len(self.raw) // 3

    def ingest(self, chunk, received_at):
        for seq, t_us, flags, vals in self.parser.feed(chunk):
            if seq > self.expected_seq:
                self.gaps += seq - self.expected_seq
            elif seq < self.expected_seq:
                self.overlaps += self.expected_seq - seq
            self.expected_seq = seq + len(vals)
            self.fifo_flags += bool(flags & 1)
            self.unknown_flags += bool(flags & ~1)
            self.anchors.append((seq, t_us * 1.e-6, len(vals), received_at))
            for xyz in vals:
                self.raw.extend(xyz)

    def verify_transport(self):
        if not self.anchors:
            raise ValueError("ESP32 returned no valid frames")
        counts = {
            "sequence gaps": self.gaps,
            "overlaps": self.overlaps,
            "CRC errors": self.parser.crc_errors,
            "invalid headers": self.parser.invalid_headers,
            "FIFO full/overrun": self.fifo_flags,
            "unknown flags": self.unknown_flags,
        }
        problems = ["%s=%s" % (key, val) for key, val in counts.items() if val]
        if problems:
            raise ValueError("Invalid acquisition: " + ", ".join(problems))

    def estimate_timebase(self, nominal_rate):
        """Fit a uniform MCU sample grid and estimate host clock offset.

        AXD1 first-sample timestamps are estimated from FIFO occupancy.
        Regression suppresses batch phase errors. Host packet arrival is an
        upper bound on the time of its final sample. Approximate the
        one-way transport delay offset using the minimum observed residual.
        This is not equivalent to Klipper MCU clocksync.
        """
        self.verify_transport()
        a = self.anchors
        if len(a) < 2:
            raise ValueError("Too few frames to estimate sampling rate")
        mean_seq = sum(v[0] for v in a) / len(a)
        mean_t = sum(v[1] for v in a) / len(a)
        var = sum((v[0] - mean_seq) ** 2 for v in a)
        if var <= 0.:
            raise ValueError("Invalid device sequence clock")
        period = sum((v[0] - mean_seq) * (v[1] - mean_t) for v in a) / var
        if not math.isfinite(period) or period <= 0.:
            raise ValueError("Invalid device timestamp clock")
        rate = 1. / period
        if not nominal_rate * .90 <= rate <= nominal_rate * 1.10:
            raise ValueError("Unexpected device sample rate: %.2f Hz" % rate)
        t0 = mean_t - period * mean_seq
        residual = max(abs(v[1] - (t0 + v[0] * period)) for v in a)
        if residual > .020:
            raise ValueError("Device timestamps are inconsistent: %.1f ms"
                             % (residual * 1000,))
        offsets = [
            v[3] - (t0 + (v[0] + v[2] - 1) * period)
            for v in a
        ]
        # With one-way receive timestamps, use a minimum-delay estimate.
        # Estimate sample zero in the Python host's monotonic clock.
        host_zero = t0 + min(offsets)
        return host_zero, period, residual


class USBWorker(threading.Thread):
    """Read USB in a background thread; never call Klipper from this thread."""
    def __init__(self, path, max_seconds, nominal_rate):
        super().__init__(name="esp32_accel_usb", daemon=True)
        self.path = path
        self.max_seconds = max_seconds
        self.nominal_rate = nominal_rate
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.data = CaptureData()

    def run(self):
        ser = None
        try:
            import serial
            ser = serial.Serial(self.path, 115200, timeout=.05,
                                write_timeout=.35, exclusive=True)
            ser.write(b"T")
            time.sleep(.15)
            ser.reset_input_buffer()
            if self.stop_event.is_set():
                return
            ser.write(b"S")
            command_at = last_frame = time.monotonic()
            while not self.stop_event.is_set():
                # Return as soon as possible instead of waiting for a large
                # requested byte count. Preserve a host time per read.
                chunk = ser.read(min(8192, ser.in_waiting) or 1)
                received_at = time.monotonic()
                before = self.data.count
                if chunk:
                    self.data.ingest(chunk, received_at)
                if self.data.count != before:
                    last_frame = received_at
                    self.ready.set()
                if received_at - command_at > self.max_seconds:
                    raise RuntimeError("Capture exceeded max_capture_seconds")
                if not self.ready.is_set() and received_at - command_at > 4.:
                    raise RuntimeError("No AXD1 frame; check firmware and USB")
                if self.ready.is_set() and received_at - last_frame > 2.:
                    raise RuntimeError("USB sample stream stopped")
                # Bound memory even if a device sends at an unexpected rate.
                if self.data.count > self.nominal_rate * self.max_seconds * 1.2:
                    raise RuntimeError("Capture sample limit exceeded")
        except Exception as exc:
            self.error = str(exc)
            logging.warning("esp32_accel USB: %s", exc)
        finally:
            if ser is not None:
                try:
                    ser.write(b"T")
                except Exception:
                    pass
                try:
                    ser.close()
                except Exception:
                    pass
            self.done.set()


class ESP32Query:
    """Minimal accelerator client consumed by resonance_tester."""
    def __init__(self, sensor, worker):
        self.sensor = sensor
        self.worker = worker
        self.request_start_time = sensor.toolhead().get_last_move_time()
        self.request_end_time = self.request_start_time
        self.finished = False
        self.sample_time_zero = 0.
        self.period = 0.
        self.clock_residual = 0.
        self.first = self.end = 0
        self.samples = None

    @property
    def sample_count(self):
        return max(0, self.end - self.first)

    @property
    def measured_rate(self):
        return 1. / self.period if self.period > 0 else 0.

    def finish_measurements(self):
        if self.finished:
            return
        sensor = self.sensor
        toolhead = sensor.toolhead()
        try:
            self.request_end_time = toolhead.get_last_move_time()
            toolhead.wait_moves()
            # Allow the final FIFO block to reach userspace after motion.
            sensor.reactor.pause(sensor.reactor.monotonic() + .15)
        finally:
            sensor.stop_capture(self.worker)

        if self.worker.error:
            raise sensor.printer.command_error(
                "ESP32 accelerometer: " + self.worker.error)
        data = self.worker.data
        try:
            host_zero, self.period, self.clock_residual = (
                data.estimate_timebase(sensor.rate))
            # Map the Python host monotonic clock to Klipper print-time.
            eventtime = sensor.reactor.monotonic()
            host_ref = time.monotonic()
            print_ref = sensor.printer.lookup_object("mcu").estimated_print_time(
                eventtime)
            self.sample_time_zero = host_zero + print_ref - host_ref
            last = self.sample_time_zero + (data.count - 1) * self.period
            # Reject captures that do not plausibly cover the motion.
            # Allow a small guard for approximate USB time alignment.
            if self.sample_time_zero > self.request_start_time + .100:
                raise ValueError("Capture did not cover motion start")
            if last < self.request_end_time - .050:
                raise ValueError("Capture did not cover motion end")
            self.first = max(0, math.ceil(
                (self.request_start_time - self.sample_time_zero) / self.period))
            self.end = min(data.count, math.floor(
                (self.request_end_time - self.sample_time_zero) / self.period) + 1)
            if self.sample_count < 1:
                raise ValueError("No samples overlap the requested print-time interval")
        except ValueError as exc:
            raise sensor.printer.command_error("ESP32 accelerometer: " + str(exc))
        self.finished = True
        logging.info("esp32_accel: %d / %d samples, %.2f Hz, MCU timestamp fit"
                     " max residual %.3f ms, non-frame bytes discarded %d",
                     self.sample_count, data.count, self.measured_rate,
                     self.clock_residual * 1000., data.parser.discarded)

    def has_valid_samples(self):
        return self.finished and self.sample_count > 0

    def get_samples(self):
        if not self.finished:
            return []
        if self.samples is None:
            raw = self.worker.data.raw
            axes = self.sensor.axes_map
            t0, period = self.sample_time_zero, self.period
            samples = []
            for n in range(self.first, self.end):
                base = 3 * n
                samples.append((
                    t0 + n * period,
                    raw[base + axes[0][0]] * axes[0][1],
                    raw[base + axes[1][0]] * axes[1][1],
                    raw[base + axes[2][0]] * axes[2][1],
                ))
            self.samples = samples
        return self.samples

    def write_to_file(self, filename):
        if not self.has_valid_samples():
            raise self.sensor.printer.command_error("ESP32: no samples to write")
        # Use a subprocess, like the native accelerometer helper, to avoid
        # doing a large file write in Klipper's reactor.
        def write_impl():
            try:
                os.nice(10)
            except OSError:
                pass
            tmp = filename + ".tmp"
            with open(tmp, "w") as f:
                f.write("#time,accel_x,accel_y,accel_z\n")
                for t, x, y, z in self.get_samples():
                    f.write("%.9f,%.6f,%.6f,%.6f\n" % (t, x, y, z))
            os.replace(tmp, filename)
        proc = multiprocessing.get_context("fork").Process(target=write_impl)
        proc.daemon = True
        proc.start()


class ESP32Accel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name().split()[-1]
        self.serial_path = config.get("serial")
        self.rate = config.getint("rate", 3200)
        if self.rate != 3200:
            raise config.error("Current AXD1 firmware only supports rate: 3200")
        self.max_seconds = config.getfloat("max_capture_seconds", 300.,
                                           minval=5., maxval=600.)
        axes = config.getlist("axes_map", ("x", "y", "z"), count=3)
        table = {}
        for i, axis in enumerate("xyz"):
            table[axis] = (i, SCALES[i])
            table["-" + axis] = (i, -SCALES[i])
        if any(a not in table for a in axes):
            raise config.error("Invalid axes_map")
        self.axes_map = [table[a] for a in axes]
        if sorted(v[0] for v in self.axes_map) != [0, 1, 2]:
            raise config.error("axes_map must contain each physical axis once")
        self.active = None
        self.bg_query = None
        self.printer.register_event_handler("klippy:shutdown", self.on_disconnect)
        self.printer.register_event_handler("klippy:disconnect", self.on_disconnect)
        gc = self.printer.lookup_object("gcode")
        gc.register_command("ESP_ACCEL_QUERY", self.cmd_query,
                            desc="Read external ESP32 accelerometer without motion")
        gc.register_command("ESP_ACCEL_STOP", self.cmd_stop,
                            desc="Stop external accelerometer acquisition")
        gc.register_mux_command("ACCELEROMETER_QUERY", "CHIP", self.name,
                                self.cmd_query, desc="Query ESP32 accelerometer")
        gc.register_mux_command("ACCELEROMETER_MEASURE", "CHIP", self.name,
                                self.cmd_measure, desc="Start/stop ESP32 recording")

    def toolhead(self):
        return self.printer.lookup_object("toolhead")

    def start_internal_client(self):
        if self.active is not None:
            if not self.active.done.is_set():
                raise self.printer.command_error(
                    "ESP32 accelerometer already recording; use ESP_ACCEL_STOP")
            self.active = None
        worker = USBWorker(self.serial_path, self.max_seconds, self.rate)
        self.active = worker
        worker.start()
        deadline = self.reactor.monotonic() + 5.
        try:
            while not worker.ready.is_set():
                if worker.done.is_set() or self.reactor.monotonic() > deadline:
                    msg = worker.error or "Timeout waiting for first USB sample"
                    raise self.printer.command_error("ESP32 accelerometer: " + msg)
                self.reactor.pause(self.reactor.monotonic() + .025)
            if worker.error or worker.done.is_set():
                raise self.printer.command_error(
                    "ESP32 accelerometer: " + (worker.error or "Capture stopped"))
            return ESP32Query(self, worker)
        except Exception:
            self.stop_capture(worker)
            raise

    def stop_capture(self, worker):
        worker.stop_event.set()
        deadline = self.reactor.monotonic() + 2.
        while not worker.done.is_set():
            if self.reactor.monotonic() > deadline:
                raise self.printer.command_error(
                    "ESP32 USB reader did not stop; unplug sensor and restart")
            self.reactor.pause(self.reactor.monotonic() + .025)
        if self.active is worker:
            self.active = None

    def on_disconnect(self, *args):
        if self.active is not None:
            self.active.stop_event.set()
        self.bg_query = None

    def cmd_query(self, gcmd):
        query = self.start_internal_client()
        self.toolhead().dwell(1.)
        query.finish_measurements()
        _, x, y, z = query.get_samples()[-1]
        gcmd.respond_info(
            "ESP32 acceleration (mm/s^2): %.3f, %.3f, %.3f\n"
            "Samples: %d | rate: %.2f Hz | CRC/gaps/FIFO flags: 0"
            % (x, y, z, query.sample_count, query.measured_rate))

    def cmd_measure(self, gcmd):
        if self.bg_query is None:
            self.bg_query = self.start_internal_client()
            gcmd.respond_info("ESP32 accelerometer measurements started")
            return
        name = gcmd.get("NAME", time.strftime("%Y%m%d_%H%M%S"))
        if not name or not name.replace("-", "").replace("_", "").isalnum():
            raise gcmd.error("Invalid NAME parameter")
        query, self.bg_query = self.bg_query, None
        query.finish_measurements()
        filename = "/tmp/esp32_accel-%s.csv" % name
        query.write_to_file(filename)
        gcmd.respond_info("Writing raw accelerometer data to %s" % filename)

    def cmd_stop(self, gcmd):
        if self.active is not None:
            self.stop_capture(self.active)
        self.bg_query = None
        gcmd.respond_info("ESP32 accelerometer stopped")


def load_config(config):
    return ESP32Accel(config)
