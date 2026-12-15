// SPDX-License-Identifier: GPL-3.0-or-later
#include <Arduino.h>
#include <SPI.h>
#include <esp_timer.h>

// Tested pin assignment, ESP32-C6 SuperMini + ADXL345
constexpr int PIN_CS = 20;
constexpr int PIN_MISO = 15;
constexpr int PIN_MOSI = 14;
constexpr int PIN_SCK = 8;
constexpr uint16_t BATCH = 16;
constexpr uint16_t MAX_BATCH = 32;
constexpr uint32_t PERIOD_NS = 312500;

SPISettings settings(4000000, MSBFIRST, SPI_MODE3);
bool running = false;
uint32_t nextSeq = 0;
// Frame: magic[4], sequence u32, estimated first sample time us u64,
// count u16, flags u16, count * (3 * int16 raw counts), CRC32 u32.
// All numbers little-endian. Flag 1 = FIFO full or overrun indication.
uint8_t frame[20 + MAX_BATCH * 6 + 4];

void wr(uint8_t reg, uint8_t val) {
  SPI.beginTransaction(settings);
  digitalWrite(PIN_CS, LOW);
  SPI.transfer(reg & 0x3f);
  SPI.transfer(val);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
}

uint8_t rd(uint8_t reg) {
  SPI.beginTransaction(settings);
  digitalWrite(PIN_CS, LOW);
  SPI.transfer(reg | 0x80);
  uint8_t val = SPI.transfer(0);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  return val;
}

void readSample(uint8_t *dst) {
  uint8_t tx[7] = {0xF2, 0, 0, 0, 0, 0, 0};
  uint8_t rx[7];
  SPI.beginTransaction(settings);
  digitalWrite(PIN_CS, LOW);
  SPI.transferBytes(tx, rx, sizeof(tx));
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  memcpy(dst, rx + 1, 6);
  // ADXL345 needs at least 5 us between FIFO pop and a new FIFO read.
  delayMicroseconds(5);
}

void put16(uint8_t* p, uint16_t v) {
  p[0] = v; p[1] = v >> 8;
}
void put32(uint8_t* p, uint32_t v) {
  for (int i = 0; i < 4; ++i) p[i] = v >> (8*i);
}
void put64(uint8_t* p, uint64_t v) {
  for (int i = 0; i < 8; ++i) p[i] = v >> (8*i);
}
uint32_t crc32(const uint8_t* p, size_t n) {
  uint32_t crc = 0xffffffffu;
  while (n--) {
    crc ^= *p++;
    for (int i = 0; i < 8; ++i)
      crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0u);
  }
  return ~crc;
}

void stopAcq() {
  running = false;
  wr(0x2D, 0);   // standby
  wr(0x38, 0);   // bypass FIFO
}
void startAcq() {
  stopAcq();
  if (rd(0x00) != 0xe5) {
    Serial.println("ERR DEVICE_ID");
    return;
  }
  wr(0x31, 0x0B); // full resolution, +/-16g, 4 wire SPI
  wr(0x2C, 0x0F); // nominal 3200 Hz
  wr(0x2E, 0x00); // no external interrupt required
  wr(0x38, 0x90); // stream FIFO, watermark 16
  rd(0x30);       // clear interrupt flags
  nextSeq = 0;
  wr(0x2D, 0x08); // measurement mode
  running = true;
}

void setup() {
  Serial.begin(115200); // USB CDC, nominal baud setting
  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, -1);
  delay(100);
  if (rd(0x00) == 0xe5) {
    stopAcq();
    Serial.println("ADXL345 READY. S=start, T=stop, I=id.");
  } else {
    Serial.println("ERR DEVICE_ID");
  }
}

void loop() {
  while (Serial.available()) {
    const int c = Serial.read();
    if (c == 'S') startAcq();
    else if (c == 'T') stopAcq();
    else if (c == 'I' && !running)
      Serial.printf("DEVICE_ID=0x%02X\n", rd(0x00));
  }
  if (!running) {
    delay(1);
    return;
  }

  const uint8_t entries = rd(0x39) & 0x3f;
  const uint64_t now = esp_timer_get_time();
  if (entries < BATCH) {
    delayMicroseconds(150);
    return;
  }
  const uint16_t n = min((uint16_t)entries, MAX_BATCH);
  const uint8_t source = rd(0x30);
  const uint16_t flags = ((entries >= MAX_BATCH) || (source & 1)) ? 1 : 0;

  // FIFO status tells us how many samples were present at observation time.
  // The estimate has up to ~one sample period of phase uncertainty.
  const uint64_t back = ((uint64_t)(n - 1) * PERIOD_NS) / 1000;
  const uint64_t firstUs = now >= back ? now - back : 0;
  memcpy(frame, "AXD1", 4);
  put32(frame + 4, nextSeq);
  put64(frame + 8, firstUs);
  put16(frame + 16, n);
  put16(frame + 18, flags);

  for (uint16_t i = 0; i < n; ++i) {
    readSample(frame + 20 + i * 6);
  }
  const size_t len = 20 + n * 6;
  put32(frame + len, crc32(frame, len));
  // Complete frames only. Host detects corruption or sequence discontinuity.
  size_t sent = 0;
  const uint64_t deadline = esp_timer_get_time() + 20000;
  while (sent < len + 4 && esp_timer_get_time() < deadline) {
    sent += Serial.write(frame + sent, len + 4 - sent);
    if (sent < len + 4) delay(1);
  }
  nextSeq += n;
  // Do not continue a broken stream indefinitely if USB is disconnected.
  if (sent != len + 4) stopAcq();
}
