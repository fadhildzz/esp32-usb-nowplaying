#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64
#define OLED_ADDR 0x3C

// Protocol v2: 460800 baud, PING -> PONG:ESP32_NP_V2,
// frame = 0xAA 0x55 'F' 'R' + flags(1 byte) + 128x64 1-bit bitmap (1024 bytes)
#define FRAME_BITMAP_SIZE 1024
#define FRAME_TIMEOUT_MS 500UL
#define FRAME_FLAG_DIM 0x02

// Optional physical push buttons (connect other leg to GND)
#define BTN_PREV 25
#define BTN_PLAY 26
#define BTN_NEXT 27
#define BTN_MODE 14

// Set to true if a 10K potentiometer is wired to GPIO 34 (3V3 / GPIO34 / GND)
#define USE_VOLUME_POT true
#define POT_PIN 34

Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1);

const int btnPins[4] = {BTN_PREV, BTN_PLAY, BTN_NEXT, BTN_MODE};
const char* btnCmds[4] = {"CMD:PREV", "CMD:PLAYPAUSE", "CMD:NEXT", "CMD:MODE"};
bool lastBtnState[4] = {HIGH, HIGH, HIGH, HIGH};
unsigned long lastDebounce[4] = {0, 0, 0, 0};

enum RxState {
  RX_IDLE,
  RX_MAGIC_55,
  RX_MAGIC_46,
  RX_MAGIC_52,
  RX_FLAGS,
  RX_BITMAP
};

RxState rxState = RX_IDLE;
uint8_t frameBuf[FRAME_BITMAP_SIZE];
uint16_t frameIndex = 0;
uint8_t frameFlags = 0;
unsigned long lastByteMs = 0;
bool isDimmed = false;

String cmdLine = "";
float potEma = -1.0f;
int lastSentVol = -1;
unsigned long lastPotMs = 0;

void setOledDim(bool dim) {
  if (isDimmed == dim) return;
  isDimmed = dim;
  display.ssd1306_command(SSD1306_SETCONTRAST);
  display.ssd1306_command(dim ? 0x05 : 0xCF);
}

void showWaitingScreen() {
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(16, 22);
  display.print("Waiting for PC...");
  display.setCursor(16, 36);
  display.print("Bridge v2 460800");
  display.display();
}

void resetFrameRx() {
  rxState = RX_IDLE;
  frameIndex = 0;
}

void applyFrame() {
  display.clearDisplay();
  display.drawBitmap(0, 0, frameBuf, 128, 64, SSD1306_WHITE);
  setOledDim((frameFlags & FRAME_FLAG_DIM) != 0);
  display.display();
}

void handleCommandLine() {
  cmdLine.trim();
  if (cmdLine == "PING") {
    Serial.println("PONG:ESP32_NP_V2");
  }
  cmdLine = "";
}

void handleMagicMismatch(uint8_t b, unsigned long now) {
  resetFrameRx();
  if (b == 0xAA) {
    rxState = RX_MAGIC_55;
    lastByteMs = now;
  }
}

void handleRxByte(uint8_t b, unsigned long now) {
  switch (rxState) {
    case RX_IDLE:
      if (b == 0xAA) {
        cmdLine = "";
        rxState = RX_MAGIC_55;
        lastByteMs = now;
      } else if (b == '\n') {
        handleCommandLine();
      } else if (b != '\r' && b >= 0x20 && b < 0x7F && cmdLine.length() < 32) {
        cmdLine += (char)b;
      }
      break;
    case RX_MAGIC_55:
      if (b == 0x55) {
        rxState = RX_MAGIC_46;
        lastByteMs = now;
      } else {
        handleMagicMismatch(b, now);
      }
      break;
    case RX_MAGIC_46:
      if (b == 0x46) {  // 'F'
        rxState = RX_MAGIC_52;
        lastByteMs = now;
      } else {
        handleMagicMismatch(b, now);
      }
      break;
    case RX_MAGIC_52:
      if (b == 0x52) {  // 'R'
        rxState = RX_FLAGS;
        lastByteMs = now;
      } else {
        handleMagicMismatch(b, now);
      }
      break;
    case RX_FLAGS:
      frameFlags = b;
      frameIndex = 0;
      rxState = RX_BITMAP;
      lastByteMs = now;
      break;
    case RX_BITMAP:
      frameBuf[frameIndex++] = b;
      lastByteMs = now;
      if (frameIndex >= FRAME_BITMAP_SIZE) {
        applyFrame();
        resetFrameRx();
      }
      break;
  }
}

void checkFrameTimeout(unsigned long now) {
  if (rxState != RX_IDLE && now >= lastByteMs && (now - lastByteMs) > FRAME_TIMEOUT_MS) {
    resetFrameRx();
  }
}

void setup() {
  Serial.setRxBufferSize(2048);
  Serial.begin(460800);

  Wire.begin(32, 33);
  Wire.setClock(400000);

  for (int i = 0; i < 4; i++) {
    pinMode(btnPins[i], INPUT_PULLUP);
  }

  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    for (;;) delay(100);
  }

  lastByteMs = millis();
  showWaitingScreen();
}

void loop() {
  unsigned long now = millis();
  checkFrameTimeout(now);

  // 1. Non-blocking serial receiver (binary frames + ASCII PING)
  while (Serial.available()) {
    int value = Serial.read();
    if (value < 0) break;
    handleRxByte((uint8_t)value, millis());
  }
  now = millis();
  checkFrameTimeout(now);

  // 2. Debounced physical buttons
  for (int i = 0; i < 4; i++) {
    bool reading = digitalRead(btnPins[i]);
    if (reading == LOW && lastBtnState[i] == HIGH && (now - lastDebounce[i] > 200)) {
      Serial.println(btnCmds[i]);
      lastDebounce[i] = now;
    }
    lastBtnState[i] = reading;
  }

  // 3. Optional 10K volume potentiometer with EMA smoothing
  if (USE_VOLUME_POT && (now - lastPotMs > 60)) {
    lastPotMs = now;
    int raw = analogRead(POT_PIN);
    if (potEma < 0.0f) potEma = raw;
    potEma = 0.25f * raw + 0.75f * potEma;
    int vol = map((int)potEma, 0, 4095, 0, 100);
    if (lastSentVol < 0 || abs(vol - lastSentVol) >= 3) {
      lastSentVol = vol;
      Serial.print("CMD:VOL:");
      Serial.println(vol);
    }
  }
}
