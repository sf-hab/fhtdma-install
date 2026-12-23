# Third-party software

## In FH-TDMA-Setup.exe

| Component | License | Source |
|-----------|---------|--------|
| esptool 4.8.1 (Espressif) | GPL-2.0-or-later | https://github.com/espressif/esptool |
| pySerial 3.5 | BSD-3-Clause | https://github.com/pyserial/pyserial |
| Python 3.12 | PSF License | https://www.python.org |
| Tcl/Tk (tkinter) | Tcl/Tk license (BSD-style) | https://www.tcl.tk |
| PyInstaller bootloader | GPL-2.0 with the bootloader exception | https://github.com/pyinstaller/pyinstaller |

esptool's complete source for the version bundled is at
https://github.com/espressif/esptool/tree/v4.8.1.

## In the bundled node firmware

The FH-TDMA firmware itself: GPL-3.0-or-later, source at https://github.com/sf-hab/fh-tdma-lora
(each release names the commit it was built from). It is built with:

| Component | License | Source |
|-----------|---------|--------|
| Arduino core for ESP32 (Espressif) | LGPL-2.1 | https://github.com/espressif/arduino-esp32 |
| ESP-IDF libraries (Espressif) | Apache-2.0 | https://github.com/espressif/esp-idf |
| RadioLib 7.1.2 (Jan Gromeš) | MIT | https://github.com/jgromes/RadioLib |
| TinyGPSPlus 1.1.0 (Mikal Hart) | LGPL-2.1-or-later | https://github.com/mikalhart/TinyGPSPlus |
| ESP8266 and ESP32 OLED driver for SSD1306 4.6.1 (ThingPulse) | MIT | https://github.com/ThingPulse/esp8266-oled-ssd1306 |
| NimBLE-Arduino 2.5.2 (h2zero) | Apache-2.0 | https://github.com/h2zero/NimBLE-Arduino |
| ESP32 Codec2 (Meshtastic build of Codec2; voice builds) | Codec2 source files: LGPL-2.1; the repository's LICENSE file: GPL-3.0 | https://github.com/meshtastic/ESP32_Codec2 |
