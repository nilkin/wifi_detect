// HLK-LD2450 radarının məlumatını olduğu kimi USB-yə ötürür.
// Lövhə: ESP32 Dev Module (WROOM-32). Əlavə kitabxana lazım deyil.
//
//   LD2450 5V  -> ESP32 5V (VIN)
//   LD2450 GND -> ESP32 GND
//   LD2450 TX  -> ESP32 GPIO16
//   LD2450 RX  -> ESP32 GPIO17

const int RADAR_RX = 16;
const int RADAR_TX = 17;
const long BAUD = 256000;

void sendCommand(const uint8_t *body, uint8_t length) {
  const uint8_t head[] = {0xFD, 0xFC, 0xFB, 0xFA, length, 0x00};
  const uint8_t tail[] = {0x04, 0x03, 0x02, 0x01};
  Serial2.write(head, sizeof(head));
  Serial2.write(body, length);
  Serial2.write(tail, sizeof(tail));
  Serial2.flush();
  delay(100);
}

void setup() {
  Serial.begin(BAUD);
  Serial2.begin(BAUD, SERIAL_8N1, RADAR_RX, RADAR_TX);
  delay(500);

  // Modul tək hədəf rejimində qalıbsa, 3 hədəf rejiminə keçir
  const uint8_t enableConfig[] = {0xFF, 0x00, 0x01, 0x00};
  const uint8_t multiTarget[] = {0x90, 0x00};
  const uint8_t endConfig[] = {0xFE, 0x00};
  sendCommand(enableConfig, sizeof(enableConfig));
  sendCommand(multiTarget, sizeof(multiTarget));
  sendCommand(endConfig, sizeof(endConfig));
}

void loop() {
  uint8_t buffer[128];
  int available = Serial2.available();
  if (available > 0) {
    int count = Serial2.readBytes(buffer, min(available, (int)sizeof(buffer)));
    Serial.write(buffer, count);
  }
}
