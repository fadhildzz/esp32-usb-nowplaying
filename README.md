# ESP32 USB Now Playing & Media Controller

A plug-and-play, **zero-API** desk media display and physical controller built for **ESP32 + 0.96" I2C OLED (SSD1306)**.
Renders a crisp 128x64 1-bit bitmap on the PC and streams it over USB Serial, so track titles in **Japanese, Korean, Mandarin, accented Latin, and other Unicode scripts** display authentically with smooth pixel marquee scrolling—plus artist, progress bar, and system volume. Works with **Spotify Free, YouTube, browsers, and VLC** on both **Linux (PipeWire + MPRIS)** and **Windows 11**.

## Why This Exists

Most ESP32 Spotify/Now Playing repositories require Wi-Fi, Spotify Developer OAuth tokens, and Spotify Premium for playback control—or only support Linux without auto-reconnect or physical buttons. This project solves those gaps:

- **Zero API keys & Zero Wi-Fi** — Runs locally over USB Serial (works great even on ESP32-WROOM-32U without an external antenna).
- **Universal media support** — Works with Spotify Free, YouTube, browser tabs, and local players.
- **Full Unicode titles** — Pillow renders Japanese (Kanji/Hiragana/Katakana), Korean, Mandarin, and accented text with real CJK fonts into a 128x64 1-bit bitmap (no transliteration to ASCII).
- **Synced Lyrics via LRCLIB** — Lightweight stdlib-only background lookup (no API keys, instant non-blocking UI), full-Unicode two-line wrapping, and automatic fallback to Title/Artist when no synced lyrics are available.
- **Physical mode switch** — Optional 4th push button on `GPIO 14` (or the System Tray **Show Synced Lyrics** toggle) switches instantly between Title/Artist and Synced Lyrics.
- **Cross-platform** — Native Linux (`playerctl` + PipeWire `wpctl`) and Windows 11 (`winrt` SMTC + `pycaw`) backends.
- **Resilient desktop daemon** — Runs in the **System Tray** with automatic port discovery (`PING`/`PONG` handshake) and **auto-reconnect** after PC sleep or USB unplug.
- **Progressive hardware** — Works with just **ESP32 + 0.96" OLED**, and seamlessly adds 3 physical media buttons and an optional 10K volume knob.
- **OLED burn-in protection** — Bridge sets the dim flag after 60 seconds of idle/stop state so the firmware lowers OLED contrast automatically.
- **Web Flasher ready** — Includes an `esp-web-tools` page for one-click browser flashing via GitHub Pages.

## Hardware & Wiring

All push buttons use the ESP32's internal `INPUT_PULLUP` resistors—no external resistors required.

| Component | Pin | ESP32 GPIO | Notes |
| :--- | :--- | :--- | :--- |
| **OLED 0.96" (SSD1306 I2C)** | `VCC` / `GND` | `3V3` / `GND` | 3.3V logic |
| **OLED 0.96" (SSD1306 I2C)** | `SCK` / `SCL` | `GPIO 33` | I2C clock (`Wire.begin(32, 33)`, 400 kHz) |
| **OLED 0.96" (SSD1306 I2C)** | `SDA` | `GPIO 32` | I2C data, address `0x3C` |
| **Push Button — Prev** *(optional)* | Leg 1 / Leg 2 | `GPIO 25` / `GND` | Previous track |
| **Push Button — Play/Pause** *(optional)* | Leg 1 / Leg 2 | `GPIO 26` / `GND` | Toggle playback |
| **Push Button — Next** *(optional)* | Leg 1 / Leg 2 | `GPIO 27` / `GND` | Next track |
| **Push Button — Mode** *(optional)* | Leg 1 / Leg 2 | `GPIO 14` / `GND` | Toggle Title/Artist ↔ Synced Lyrics (`CMD:MODE`) |
| **10K Potentiometer** *(optional)* | Left / Mid / Right | `3V3` / `GPIO 34` / `GND` | Set `USE_VOLUME_POT true` in firmware |

## Serial Protocol v2 (`460800` baud)

Firmware and bridge **must both be v2** (the v1 text packet protocol is replaced by binary bitmap frames).

| Direction | Format | Description |
| :--- | :--- | :--- |
| Host -> ESP32 | `PING` | Handshake probe for automatic port detection |
| ESP32 -> Host | `PONG:ESP32_NP_V2` | Handshake acknowledgement |
| Host -> ESP32 | `0xAA 0x55 0x46 0x52` + `flags` (1 byte) + `bitmap` (1024 bytes) | 128x64 1-bit bitmap frame, MSB-first (matches `PIL.Image("1", (128, 64)).tobytes()`). `flags & 0x02` enables OLED dim. Frames are sent on state/progress/dim change and at ~10 FPS while the title scrolls. |
| ESP32 -> Host | `CMD:PLAYPAUSE` / `CMD:NEXT` / `CMD:PREV` | Physical button trigger |
| ESP32 -> Host | `CMD:MODE` | Physical Mode button: toggle Synced Lyrics instantly |
| ESP32 -> Host | `CMD:VOL:<0-100>` | Smoothed potentiometer volume change |

## Quick Start

### 1. Flash the Firmware
- **Arduino IDE**: Open `firmware/esp32_nowplaying/esp32_nowplaying.ino`, install `Adafruit SSD1306` and `Adafruit GFX Library`, select **ESP32 Dev Module**, and upload.
- **PlatformIO**: Run `pio run -t upload` inside `firmware/`.

### 2. Install the PC Bridge

**Linux (Arch / CachyOS / PipeWire)**
```bash
sudo pacman -S playerctl noto-fonts-cjk
cd bridge
uv venv && source .venv/bin/activate
uv pip install -e .
```
*(Ensure your user is in the `uucp` or `dialout` group to access `/dev/ttyUSB0`. `noto-fonts-cjk` provides the CJK glyphs for Japanese/Korean/Chinese titles; Windows uses built-in fonts automatically.)*

**Windows 11**
```powershell
cd bridge
uv venv
.venv\Scripts\activate
uv pip install -e ".[windows]"
```

### 3. Run
```bash
# Run with System Tray icon (auto-detects ESP32 port)
nowplaying-bridge

# Or specify port / headless CLI mode
nowplaying-bridge --port /dev/ttyUSB0 --headless

# Disable Synced Lyrics (Title/Artist layout only)
nowplaying-bridge --no-lyrics
```

Synced lyrics are fetched in the background from [LRCLIB](https://lrclib.net) using only the Python standard library (`User-Agent: esp32-usb-nowplaying/2.0`), cached locally for up to 32 tracks, and never block the serial render loop. Use the `GPIO 14` Mode button or the System Tray menu item **Show Synced Lyrics** to toggle lyrics instantly.

### 4. Auto-Start on Linux (systemd user service)
Edit the `ExecStart` path in `scripts/nowplaying-bridge.service`, then:
```bash
mkdir -p ~/.config/systemd/user
cp scripts/nowplaying-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nowplaying-bridge.service
```

## Running Tests
```bash
cd bridge
python -m unittest discover -s tests -v
```

## Publishing a Web Flasher (GitHub Pages)
1. Compile the firmware and export the merged binary to `web-flasher/firmware.bin`.
2. Enable **GitHub Pages** pointing to the `web-flasher/` directory (or deploy via GitHub Actions).
3. Users can plug in their ESP32 and click **Install Firmware** directly in Chrome or Edge.

## License
MIT License — see [LICENSE](LICENSE).
