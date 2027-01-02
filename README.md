<!-- project header: keep the same in fh-tdma-lora, fhtdma-install, fhtdma-pi and fhtdma-web -->
<img src="docs/logo.svg" width="48" height="48" alt="FH-TDMA LoRa logo">

**FH-TDMA LoRa**: frequency-hopping LoRa networking, licence-free or amateur.
This repository is the setup utility.

| I want to... | Go to |
|---|---|
| install a node | [Setup utility](https://github.com/sf-hab/fhtdma-install/releases/latest) (Windows, Linux) |
| use my radio | [Phone terminal](https://sf-hab.github.io/fhtdma-web/) (browser, USB or Bluetooth) |
| build or develop | [Firmware](https://github.com/sf-hab/fh-tdma-lora) and hardware documentation |
| connect networks | [Raspberry Pi bridge](https://github.com/sf-hab/fhtdma-pi) |

To send a first message you don't need to clone anything: flash two boards with the setup
utility, then open the phone terminal.

---

# FH-TDMA Setup Utility

A program for Windows and Linux (PCs and Raspberry Pi) that flashes an FH-TDMA LoRa node
and sets it up for a net in one window: pick the board, enter the net and node call signs, pick the band, and press
**Flash firmware**. No PlatformIO, Python or terminal program needed.

![FH-TDMA Setup Utility](docs/screenshot.png)

## Download

**[Releases](../../releases)**: download `FH-TDMA-Setup.exe` from the newest release and run
it. Each release carries the firmware for every supported board, built from the
[firmware source](https://github.com/sf-hab/fh-tdma-lora) (the release notes name the exact
commit). A release is made only for a firmware version the maintainer has marked ready
after testing, so the newest firmware on `main` may not have a release yet.

Windows may say "Windows protected your PC" the first time, since the program isn't
code-signed: **More info > Run anyway**.

### Linux

Each release also has `FH-TDMA-Setup-linux-x86_64.tar.gz` for ordinary PCs and
`FH-TDMA-Setup-linux-arm64.tar.gz` for a Raspberry Pi with 64-bit Raspberry Pi OS (and other
ARM64 Linux). They need a desktop and glibc 2.35 or newer (Ubuntu 22.04, Debian 12, Raspberry
Pi OS Bookworm or newer). `uname -m` says which you need: `x86_64` or `aarch64`.

```
tar xzf FH-TDMA-Setup-linux-*.tar.gz
./FH-TDMA-Setup
```

One time only, let your user open USB serial ports (they belong to the `dialout` group, which
a new Linux user isn't in), then log out and back in (on a Pi, reboot):

```
sudo usermod -aG dialout $USER
```

Until then the utility says so when you pick the port. On a Pi bridge, stop the bridge before
using its board's port (`sudo systemctl stop fhbridge`, and `start` after). Boards are
`/dev/ttyUSBn` (Heltec, LilyGO, T-Beam) or `/dev/ttyACMn` (XIAO). On 32-bit Raspberry Pi OS
or an older Linux, run it from source (below). More in [docs/linux.txt](docs/linux.txt), which
is also inside the download.

## Supported boards

| Board | Radio | Bands |
|-------|-------|-------|
| Heltec WiFi LoRa 32 V3 / V3.2 | SX1262 | 915 MHz, 33 cm |
| Seeed XIAO ESP32-S3 + Wio-SX1262 | SX1262 | 915 MHz, 33 cm |
| Seeed XIAO ESP32-S3 + Wio-SX1262, with voice | SX1262 | 915 MHz, 33 cm |
| Heltec WiFi LoRa 32 V2 | SX1276 | 915 MHz, 33 cm |
| LilyGO T3 LoRa32 V2.1_1.6 | SX1276 | 915 MHz, 33 cm |
| LilyGO T-Beam, 915 MHz | SX1276 or SX1262 | 915 MHz, 33 cm |
| LilyGO T-Beam, 433 MHz | SX1276 or SX1262 | 70 cm |
| Ebyte E22-400M22S on an ESP32 DevKitC | SX1262 | 70 cm |
| LilyGO T-Beam Supreme (ESP32-S3), 915 MHz | SX1262 | 915 MHz, 33 cm |

The XIAO is listed twice. Pick **with voice** only if you added the voice parts: an INMP441
microphone, a MAX98357A amplifier and a push-to-talk button (wiring in the
[firmware's wiring notes](https://github.com/sf-hab/fh-tdma-lora/blob/main/docs/wiring.md)).
That build has no OLED display. The plain XIAO entry is for text and position only. The
Heltec V3 needs no choice: its one build works with or without the same voice parts.

Not in the utility: the RAK WisBlock boards (RAK4631, RAK 1 W kit). They have an nRF52840
processor that takes firmware through its own USB bootloader, not esptool; flash them with
PlatformIO as described in the
[firmware's board notes](https://github.com/sf-hab/fh-tdma-lora/blob/main/docs/boards.md).

915 MHz is unlicensed (FCC Part 15). 33 cm and 70 cm are amateur bands (Part 97): the
node call sign must be your amateur call sign, and the node won't transmit without one.

## Using it

Close PuTTY (on Linux: screen, minicom, `pio device monitor`) and any other terminal on the
board's port first.

1. **Select hardware.** Plug the board in. The utility lists boards on USB and suggests
   the board type from the USB chip. Several boards share a USB chip (the CP2102 is on
   Heltec V3, Heltec V2 and many LilyGO boards), so check the board type. **Identify**
   reads the ESP32 chip (the board restarts) and narrows the list. If the board already
   runs FH-TDMA firmware, its net, call sign, band and GPS pins are read and filled in.
2. **Configure network.** The network call sign is the same on every node of a net: it
   seeds the frequency hopping. Only the bands the board's radio suits can be picked.
   Max TX power is optional; blank keeps the board's setting.
3. **Configure node.** The node's own call sign, different on every node. **Suggest**
   gives the next free `NETCALL-n`. The utility remembers which call sign went on which
   board (by the ESP32's MAC address, in `%APPDATA%\FH-TDMA-Setup\nodes.json`, on Linux
   `~/.config/FH-TDMA-Setup/nodes.json`) and warns
   before a call sign goes on a second board. GPS:
   - *Automatic detection*: the node watches its free pins for GPS data and the GPS pins
     are set to match (this also catches swapped TX and PPS wires). No GPS is fine: that
     node takes its time from the net.
   - *Board default pins*, *Keep the board's current pins*, or *Custom pins* (GPIO
     numbers, not header pin numbers).
4. **Program device.** The firmware's SHA-256 is checked before flashing, the chip is
   checked against the board type, and esptool verifies each image after writing.
   Flashing keeps the board's saved settings unless you tick **Erase all saved settings
   first**. Untick **Flash firmware** to change settings only. Then the utility sends the
   settings, restarts the node if the band or GPS pins changed, and reads them back.

Then plug in the next board and press **Refresh**.

## Running from source

Windows, macOS or Linux with Python 3.10 or newer (with Tk):

```
pip install -r requirements.txt
python fhsetup.py
```

On Debian, Ubuntu or Raspberry Pi OS (32-bit too):

```
sudo apt install python3-tk python3-venv git
git clone https://github.com/sf-hab/fhtdma-install && cd fhtdma-install
python3 -m venv --system-site-packages venv && venv/bin/pip install -r requirements.txt
venv/bin/python fhsetup.py
```

Without a `firmware/` folder next to `fhsetup.py` it changes settings only. To build the
firmware too (needs PlatformIO: `pip install platformio`):

```
git clone https://github.com/sf-hab/fh-tdma-lora
python build_firmware.py --source fh-tdma-lora
pyinstaller --onefile --windowed --name FH-TDMA-Setup --add-data "firmware;firmware" --collect-data esptool fhsetup.py
```

(On macOS or Linux, write `firmware:firmware` in `--add-data`.) Tests:
`python test_fhcore.py` (the serial tests use `sim_node.py`, a pretend node, and need Linux).

Files: `fhsetup.py` is the window, `fhcore.py` everything else (board list, USB ports,
firmware check, flashing through esptool, the node's terminal commands).

## Status

Working, before 1.0. Releases are built by GitHub Actions and named after the firmware they
carry (`setup-<firmware version>`): see [Releases](../../releases). The newest release is the
supported one.

### Making a release (maintainer)

A new firmware version on `main` of the firmware repository publishes nothing by itself. To
release a version you have tested and marked ready, on the GitHub website:

1. Open **Actions > Release** in this repository and press **Run workflow** (top right of the
   run list).
2. In **Firmware version you have marked ready**, type the version, e.g. `0.38.13`. Leave the
   branch as `main` and the firmware branch, tag or commit as `main`, or give the commit you
   tested if `main` has moved on since.
3. Press the green **Run workflow**. It builds every board, tests, and publishes
   `setup-<version>` about 10 to 15 minutes later. If the firmware there isn't that version, it stops
   before building and publishes nothing.

To build and test without publishing, untick **Publish the release**.

## Known limitations

- Windows and Linux downloads only. On macOS, run it from source (above).
- The Windows program isn't code-signed, so Windows warns the first time.
- The RAK WisBlock (nRF52840) boards can't be flashed by it: use PlatformIO.
- Several boards share a USB chip, so check the board type it suggests (**Identify** helps).
- The Linux downloads need glibc 2.35 or newer; on older systems or 32-bit Raspberry Pi OS,
  run from source.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) (report security problems
privately, not as an issue).

## License

The utility's source code is under the GNU General Public License, version 2 or (at your
option) any later version: see [LICENSE](LICENSE). The bundled firmware is under the GNU
GPL version 3 or later, with its source at https://github.com/sf-hab/fh-tdma-lora. The
Windows and Linux programs bundle other software under their own licenses: see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
