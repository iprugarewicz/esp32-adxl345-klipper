# AXD1 USB protocol

The ESP32 USB Serial/JTAG transport is opened at a nominal 115200 baud. This setting does not constrain a native USB link in the same way as a physical UART.

Commands (ASCII bytes, no newline required):

| Byte | Meaning |
|---|---|
| S | Reset capture/FIFO, check device ID, configure 3200 Hz and start |
| T | Stop acquisition and set bypass/standby |
| I | Request text device ID while idle |

Sample frames are little-endian:

| Field | Bytes | Type |
|---|---:|---|
| Magic | 4 | ASCII AXD1 |
| First sample sequence | 4 | uint32 |
| Estimated MCU time of first sample (microseconds since boot) | 8 | uint64 |
| Sample count | 2 | uint16, 1..32 |
| Flags | 2 | uint16 (bit 0 = FIFO full/overrun indication) |
| Sample data | 6 × count | signed int16 X, Y, Z raw values |
| CRC | 4 | IEEE CRC32 over header + sample data |

FIFO timestamps are estimated at observation time from occupancy and nominal sample period. Host software fits an approximately uniform sample grid to device timestamps rather than trusting USB arrival intervals. The Klipper adapter estimates absolute alignment using the minimum observed packet-arrival offset; this is a one-way approximation, not the native MCU clocksync protocol. Actual ODR may differ from 3200 Hz. Sensor overflow detection is conservative: sequence gaps indicate USB/transport loss, while FIFO-full/overrun flags are required to flag potential samples overwritten within the sensor. The absence of observed flags is not a formal proof against every possible internal loss.

The diagnostic receiver validates the CRC and header, resynchronizes using magic, and counts sequence gaps, overlaps and FIFO flags. Klipper's adapter rejects a measurement with transport errors, unexpected rate or inconsistent timestamps rather than silently using corrupted data.
