#include "DHT.h"
#include <Arduino.h>
#include <avr/pgmspace.h>

// ============= DHT SETTINGS =============
#define DHTPIN 2
#define DHTTYPE DHT11   // Change to DHT21 or DHT22 if needed
DHT dht(DHTPIN, DHTTYPE);

// ============= SIT CIPHER =============
uint8_t ROL8(uint8_t x, uint8_t n) {
  return ((x << n) | (x >> (8 - n))) & 0xFF;
}

void sit_encrypt_round(uint8_t *block, uint8_t key_byte) {
  for (int i = 0; i < 8; i++) {
    block[i] = ROL8(block[i], 1) ^ key_byte;
  }
}

void SIT_encrypt(uint8_t *block, const uint8_t *key) {
  for (int r = 0; r < 16; r++) {
    sit_encrypt_round(block, key[r % 8]);
  }
}

// ============= HELPERS =============
// Generate random 8-byte session key
void generate_session_key(uint8_t *key) {
  for (int i = 0; i < 8; i++) {
    key[i] = random(0, 256);
  }
}

// Base64 encoding (minimal)
const char b64chars[] PROGMEM =
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

String base64_encode(const uint8_t *data, size_t len) {
  String out;
  int val = 0, valb = -6;
  for (size_t i = 0; i < len; i++) {
    val = (val << 8) + data[i];
    valb += 8;
    while (valb >= 0) {
      out += (char)pgm_read_byte(&b64chars[(val >> valb) & 0x3F]);
      valb -= 6;
    }
  }
  if (valb > -6) out += (char)pgm_read_byte(&b64chars[((val << 8) >> (valb + 8)) & 0x3F]);
  while (out.length() % 4) out += '=';
  return out;
}

// Pad JSON string to 8-byte multiple
int pad_to_blocks(uint8_t *out, const char *s) {
  int len = strlen(s);
  int padded = ((len + 7) / 8) * 8;
  for (int i = 0; i < padded; i++) {
    out[i] = (i < len) ? s[i] : 0;
  }
  return padded;
}

// ============= ARDUINO SETUP =============
void setup() {
  Serial.begin(9600);
  dht.begin();
  randomSeed(analogRead(0)); // seed RNG from floating pin
  delay(2000);
  Serial.println("[Arduino] Ready.");
}

// ============= MAIN LOOP =============
void loop() {
  float h = dht.readHumidity();
  float t = dht.readTemperature();

  // Build valid JSON string
  String json = "{";
  if (isnan(t)) {
    json += "\"temp\":null";
  } else {
    json += "\"temp\":" + String(t, 2);
  }
  json += ", ";
  if (isnan(h)) {
    json += "\"humidity\":null";
  } else {
    json += "\"humidity\":" + String(h, 2);
  }
  json += "}";

  // Session key
  uint8_t session_key[8];
  generate_session_key(session_key);

  // Pad JSON into blocks
  uint8_t buf[128];
  int padded_len = pad_to_blocks(buf, json.c_str());

  // Encrypt with SIT (block-by-block)
  for (int i = 0; i < padded_len; i += 8) {
    SIT_encrypt(&buf[i], session_key);
  }

  // Encode outputs
  String key_b64 = base64_encode(session_key, 8);
  String data_b64 = base64_encode(buf, padded_len);

  // Send as: sessionKey|ciphertext
  Serial.print(key_b64);
  Serial.print("|");
  Serial.println(data_b64);

  delay(10000); // wait 5 sec before next reading
}
