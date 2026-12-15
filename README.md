# ESP32-C6 ADXL345 accelerometer for Klipper

**English** | [Polski](README.pl.md)

A compact DIY USB accelerometer for input-shaper calibration, using an ESP32-C6 SuperMini and an ADXL345 breakout. It provides data to Klipper's existing resonance tester through a Python extension, without porting the whole Klipper MCU firmware to ESP32.

**Status: experimental, hardware-tested prototype.** The USB acquisition path, stationary noise measurement, X-axis diagnostic resonance sweep, and full X/Y input-shaper calibration have been demonstrated on an Ender 3 Pro with a Sprite Pro extruder running Klipper v0.13.0-649-g4767a8ed. The full calibration used an enclosure attached with temporary tape; results have not yet been validated using rigid production mounts. The ESP32 firmware is not a native Klipper MCU; the host adapter estimates device-to-host time alignment rather than using Klipper's native clock synchronization. The mount design is intentionally not included until verified.

## Features
- ADXL345 full-resolution ±16 g, nominal 3200 Hz, SPI mode 3 at 4 MHz.
- Polls the sensor's stream FIFO and sends sample batches over USB Serial/JTAG.
- Little-endian AXD1 binary frames with sequence numbers, MCU timestamps and CRC32.
- Checks transport gaps, overlaps, corrupt frames and FIFO-full/overrun indications.
- Hooks into Klipper's existing resonance analysis and input-shaper selection.
- Opens the sensor's USB serial port only when acquiring; the printer can start with the module unplugged.
- No changes to files tracked by upstream Klipper.

## Hardware

Tested with an ESP32-C6 SuperMini. GPIO numbers, not physical header indices:

| ADXL345 | ESP32-C6 |
|---|---|
| VCC | 3.3 V |
| GND | GND |
| CS | GPIO20 |
| SDA / SDI / MOSI | GPIO14 |
| SDO / MISO | GPIO15 |
| SCL / SCLK | GPIO8 |
| INT1, INT2 | Unconnected (not needed by the polling firmware) |

Use 3.3 V-compatible hardware. Board revisions differ; verify the actual pinout, power and USB connections before applying power. Do not short exposed PCB pads to the printer. GPIO8 and GPIO15 can have onboard LED or strapping functions depending on the C6 board. The onboard RGB LED may react to SPI clock traffic on GPIO8. On the tested board, GPIO9 (BOOT) gave unreliable SPI above 150 kHz, so it was replaced with GPIO8. After wiring, verify cold boot, firmware upload, and reliable SPI on your specific board.

The tested prototype is a compact **sandwich module**: the ESP32-C6 SuperMini and ADXL345 breakout are placed back-to-back and soldered together using short connections. The assembled module needs only one USB cable for power and data; no separate SPI cable runs to the printer host.

Insulate the facing PCBs, support both boards rigidly inside the enclosure and provide USB cable strain relief. On bed-slinger printers use separate rigid mounting points for the toolhead (X) and bed (Y).

## 1. Flash the firmware

Open [firmware/esp32_adxl345/esp32_adxl345.ino](firmware/esp32_adxl345/esp32_adxl345.ino) in Arduino IDE with the **esp32 by Espressif Systems** board package.

- Select **ESP32C6 Dev Module**.
- Enable **USB CDC On Boot**.
- Upload the sketch, then close Serial Monitor.
- Connect the accelerometer to the Linux Klipper host.

Find its stable USB serial path:

```bash
ls -l /dev/serial/by-id/
```

Choose the Espressif device belonging to this sensor, not the printer's MCU.

## 2. Run an independent data acquisition test

Clone this repository on the Klipper host:

```bash
git clone https://github.com/iprugarewicz/esp32-adxl345-klipper.git
cd esp32-adxl345-klipper
```

Use the existing Klipper virtual environment if available (KIAUH commonly installs it at `~/klippy-env`), or another Python environment with pyserial:

```bash
PORT='/dev/serial/by-id/REPLACE_WITH_YOUR_ESP32_USB_DEVICE'
~/klippy-env/bin/python tools/receive_adxl.py "$PORT" --seconds 10 --csv adxl_test.csv
```

The example requires replacing the path with the actual USB device. Do not have the serial monitor or another capture program open at the same time. This test never moves the printer. Expect about 32,000 samples in 10 seconds, a rate near 3200 Hz, no transport gaps/overlaps, CRC errors or FIFO flags. The firmware runs at the nominal ADXL345 ODR; the measured oscillator rate may differ slightly. The optional CSV is diagnostic only; it is not synchronized to printer movement.

## 3. Install the Klipper extension

From the repository directory, create a symlink. If you already have a different file or symlink at this destination, inspect it and back it up before replacing it.

```bash
ln -s "$PWD/klipper/esp32_accel.py" "$HOME/klipper/klippy/extras/esp32_accel.py"
grep -qxF '/klippy/extras/esp32_accel.py' "$HOME/klipper/.git/info/exclude" ||
  printf '%s\n' '/klippy/extras/esp32_accel.py' >> "$HOME/klipper/.git/info/exclude"
```

The path assumes a standard user-local Klipper Git checkout; adjust if your installation differs. The local Git exclusion avoids an untracked-file warning without modifying upstream-tracked files.

Add the following to `printer.cfg`, using your own stable serial path:

```ini
[esp32_accel]
serial: /dev/serial/by-id/REPLACE_WITH_YOUR_ESP32_USB_DEVICE
rate: 3200
axes_map: x,y,z
```

Run `RESTART` in the Klipper console. If the new module has not loaded, restart the Klipper service and check its log. Test a stationary sensor:

```text
ESP_ACCEL_QUERY
```

You can also use `ACCELEROMETER_QUERY CHIP=esp32_accel` and `ACCELEROMETER_MEASURE CHIP=esp32_accel` (start/stop). `ESP_ACCEL_STOP` aborts an active sensor capture, **not** printer motion.

Once the query works, add the native resonance tester. Choose a probe point safe for your printer; the following coordinates are an example, not a universal setting.

```ini
[resonance_tester]
accel_chip: esp32_accel
probe_points:
    110, 110, 20
```

Restart and run `MEASURE_AXES_NOISE` with the sensor stationary. The existing diagnostic measurements were approximately 16.7, 19.8, and 33.5 along X/Y/Z.

## 4. Measure resonances

**Only proceed with a rigid, electrically insulated mount, cable strain relief and verified travel clearance**. Watch the printer during the first sweep. The tests deliberately excite vibrations; stop the printer if the module detaches or motion becomes unsafe. Follow the [official Klipper measurement instructions](https://www.klipper3d.org/Measuring_Resonances.html).

For a bed-slinger, home the printer, attach the sensor to the toolhead for X, and measure. A conservative initial validation sweep is:

```text
G28
TEST_RESONANCES AXIS=X FREQ_END=50 ACCEL_PER_HZ=20
```

This reduced sweep is only a functional test, not a complete calibration. For actual calibration with a rigid mount, run `SHAPER_CALIBRATE AXIS=X`, transfer the sensor to the bed, run `SHAPER_CALIBRATE AXIS=Y`, review the results, then `SAVE_CONFIG`. Ensure the printer is in a safe state before moving the sensor. Do not rely on an adhesive/foam-only temporary mount for the final calibration.

## Updates and troubleshooting

Normal Klipper Git updates do not need a fork: the custom source lives outside upstream. Confirm the symlink still exists and repeat the query and noise tests after updates:

```bash
readlink -e ~/klipper/klippy/extras/esp32_accel.py
```

If a reinstallation removes the symlink, recreate it. Klipper's internal accelerometer API is not guaranteed stable across all versions; if an update breaks compatibility, remove/comment out both custom configuration sections to restore the printer, and report the Klipper revision and log error. Do not paste configuration with your USB ID replaced by the example placeholder, and do not leave a missing module referenced in printer.cfg.

If the custom serial path is unavailable, check your device path, permissions, USB cable and whether another application has opened it. Run the independent capture test first. If you see lost frames, FIFO flags or CRC failures, do not calibrate until the fault is fixed.

## Repository layout

```
firmware/esp32_adxl345/esp32_adxl345.ino
klipper/esp32_accel.py
tools/receive_adxl.py
config/esp32_accel.cfg
docs/protocol.md
tests/test_protocol.py
```

Run synthetic host tests (no connected printer required):

```bash
python3 -m unittest discover -s tests -v
```

## Validation

- Standalone 10 s capture: 32,465 samples, estimated 3186.78 Hz, no sequence gaps/overlaps, CRC errors or FIFO flags.
- Native Klipper query: 3197 samples, estimated 3197.32 Hz, no reported transport/FIFO failures.
- Klipper MEASURE_AXES_NOISE and reduced X-axis TEST_RESONANCES completed. The temporary mount showed a broad peak around 38–39 Hz.
- Complete SHAPER_CALIBRATE runs for both X and Y completed with the enclosed module temporarily attached by tape. Klipper recommended 3HUMP_EI at 69.0 Hz for X (predicted remaining vibrations 0.5%, suggested acceleration limit 3200 mm/s²) and MZV at 38.6 Hz for Y (predicted remaining vibrations rounded to 0.0%, suggested acceleration limit 4400 mm/s²). Both parameters were saved to printer.cfg. These values are specific to that printer and temporary mount, not universal recommendations.
- No full production mounting, long-run soak, post-update compatibility or native clock synchronization guarantees.

The firmware and host tools are shared under GPL-3.0-or-later; see [LICENSE](LICENSE). Contributions are welcome, especially hardware validation and compatibility reports.
