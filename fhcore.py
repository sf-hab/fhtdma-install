"""FH-TDMA Setup Utility: everything except the window.

Board list, USB detection, the bundled firmware (manifest + SHA-256 check),
flashing with esptool, and talking to a node's serial terminal to read and
change its settings. fhsetup.py is the window; test_fhcore.py tests this file.
"""

import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import subprocess
from dataclasses import dataclass, field

import serial
import serial.tools.list_ports

BAUD = 115200
WINDOWS = os.name == "nt"

# ---------------------------------------------------------------------------
# Boards. env = PlatformIO env in platformio.ini. bands = what the board's radio
# and RF filter suit (the first is the default). gps = firmware default pins
# (rx, tx, pps; None = not wired), from include/config.h.
# usb = USB VID:PID of the board's USB chip, used to suggest boards for a port.

CP210X = "10C4:EA60"
CH9102 = "1A86:55D4"
CH340 = "1A86:7523"
ESP_NATIVE = "303A:1001"
# Native USB on an ESP32-S3 shows up with Espressif's VID (303A:1001 for the
# USB-Serial-JTAG, other PIDs for TinyUSB or the ROM) or Seeed's (2886:xxxx, XIAO).
NATIVE_VIDS = ("303A", "2886")


@dataclass
class Board:
    env: str
    name: str
    chip: str            # esptool chip name
    radio: str
    bands: list
    gps: tuple
    usb: list
    note: str = ""


BOARDS = [
    Board("heltec_v3", "Heltec WiFi LoRa 32 V3 / V3.2", "esp32s3", "SX1262", ["915", "33cm"],
          (1, None, 7), [CP210X], "voice/audio capable"),
    Board("xiao_s3_wio", "Seeed XIAO ESP32-S3 + Wio-SX1262", "esp32s3", "SX1262", ["915", "33cm"],
          (44, 43, 1), [ESP_NATIVE]),
    Board("xiao_s3_wio_voice", "Seeed XIAO ESP32-S3 + Wio-SX1262, with voice", "esp32s3", "SX1262",
          ["915", "33cm"], (44, 43, 1), [ESP_NATIVE], "INMP441 mic, MAX98357A amp, PTT; no OLED"),
    Board("heltec_v2", "Heltec WiFi LoRa 32 V2", "esp32", "SX1276", ["915", "33cm"],
          (23, 17, 39), [CP210X]),
    Board("lora32_v21", "LilyGO T3 LoRa32 V2.1_1.6", "esp32", "SX1276", ["915", "33cm"],
          (34, 4, 39), [CH9102, CP210X, CH340]),
    Board("tbeam", "LilyGO T-Beam, SX1276, 915 MHz", "esp32", "SX1276", ["915", "33cm"],
          (34, 12, 37), [CP210X, CH9102, CH340], "built-in GPS"),
    Board("tbeam_sx1262", "LilyGO T-Beam, SX1262, 915 MHz", "esp32", "SX1262", ["915", "33cm"],
          (34, 12, 37), [CP210X, CH9102, CH340], "built-in GPS"),
    Board("tbeam_433", "LilyGO T-Beam, SX1276, 433 MHz", "esp32", "SX1276", ["70cm"],
          (34, 12, 37), [CP210X, CH9102, CH340], "built-in GPS; 70 cm only"),
    Board("tbeam_sx1262_433", "LilyGO T-Beam, SX1262, 433 MHz", "esp32", "SX1262", ["70cm"],
          (34, 12, 37), [CP210X, CH9102, CH340], "built-in GPS; 70 cm only"),
    Board("e22_400m_esp32", "Ebyte E22-400M22S on an ESP32 DevKitC", "esp32", "SX1262", ["70cm"],
          (16, 17, 4), [CP210X, CH340, CH9102], "70 cm only"),
    Board("tbeam_supreme", "LilyGO T-Beam Supreme, 915 MHz", "esp32s3", "SX1262", ["915", "33cm"],
          (9, 8, 6), [ESP_NATIVE], "built-in GPS; press RST after a manual bootloader upload"),
]

BOARD_BY_ENV = {b.env: b for b in BOARDS}

# Firmware builds the utility leaves out on purpose, and why. These boards have an
# nRF52840, not an ESP32: they take firmware through their own USB bootloader, which
# esptool can't drive, so they are flashed with PlatformIO instead.
NOT_IN_UTILITY = {
    "rak4631": "RAK WisBlock RAK4631 (nRF52840): flash with PlatformIO",
    "rak3401_1w": "RAK 1 W kit, RAK3401 (nRF52840): flash with PlatformIO",
}

BAND_LABELS = {
    "915": "915 MHz (Part 15)",
    "33cm": "33 cm (Part 97)",
    "70cm": "70 cm (Part 97)",
}

CHIP_NAMES = {"esp32": "ESP32", "esp32s3": "ESP32-S3"}


def chip_from_esptool_name(name):
    """'ESP32-S3' / 'ESP32-S3 (QFN56) (revision v0.2)' / 'ESP32-D0WD-V3' -> esptool chip id."""
    n = name.upper()
    if n.startswith("ESP32-S3"):
        return "esp32s3"
    if n.startswith("ESP32-S2"):
        return "esp32s2"
    if n.startswith("ESP32-C3"):
        return "esp32c3"
    if n.startswith("ESP32"):
        return "esp32"
    return name.lower()


# ---------------------------------------------------------------------------
# Call signs

def valid_net_call(s):
    return 1 <= len(s) <= 10 and " " not in s and all(33 <= ord(c) <= 126 for c in s)


def valid_node_call(s):
    return 1 <= len(s) <= 8 and all(33 <= ord(c) <= 126 for c in s)


_CALL_RE = re.compile(r"^[A-Z0-9]{1,2}[0-9][A-Z]{1,4}(-[0-9A-Z]{1,2})?$")


def looks_like_call(s):
    """Close to the firmware's looksLikeCall: a ham call with an optional -SSID."""
    s = s.upper()
    return bool(_CALL_RE.match(s)) and any(c.isdigit() for c in s.split("-")[0])


# ---------------------------------------------------------------------------
# USB ports

@dataclass
class Port:
    device: str
    description: str
    vidpid: str            # "10C4:EA60" or ""
    serial_number: str = ""

    def chip_label(self):
        return {
            CP210X: "Silicon Labs CP210x USB serial",
            CH9102: "WCH CH9102 USB serial",
            CH340: "WCH CH340 USB serial",
        }.get(self.vidpid) or ("ESP32-S3 native USB" if self.native() else
                                (self.description or "serial port"))

    def native(self):
        return self.vidpid[:4] in NATIVE_VIDS

    def candidates(self):
        """Boards that use this USB chip, most likely first."""
        if self.native():
            return [b for b in BOARDS if ESP_NATIVE in b.usb]
        return [b for b in BOARDS if self.vidpid in b.usb]


def list_ports(all_ports=False):
    out = []
    for p in serial.tools.list_ports.comports():
        vp = ""
        if p.vid is not None and p.pid is not None:
            vp = "%04X:%04X" % (p.vid, p.pid)
        port = Port(p.device, p.description or "", vp, p.serial_number or "")
        if all_ports or port.candidates():
            out.append(port)

    def key(p):
        m = re.search(r"(\d+)$", p.device)
        return (re.sub(r"\d+$", "", p.device), int(m.group(1)) if m else 0)
    return sorted(out, key=key)


def port_access_problem(device):
    """Linux and macOS: why this user can't open the port, in words, or "" if it can.
    New Linux users usually can't: serial ports belong to the dialout group (uucp on
    some systems), and a new group membership only counts after logging in again."""
    if WINDOWS or not os.path.exists(device) or os.access(device, os.R_OK | os.W_OK):
        return ""
    try:
        import grp
        import pwd
        gid = os.stat(device).st_gid
        group = grp.getgrgid(gid).gr_name
        user = pwd.getpwuid(os.getuid()).pw_name
        listed = user in grp.getgrgid(gid).gr_mem or pwd.getpwnam(user).pw_gid == gid
    except (ImportError, KeyError, OSError):
        return ("Your user may not open %s. On Linux add yourself to the dialout group: "
                "sudo usermod -aG dialout $USER, then log out and back in." % device)
    mode = os.stat(device).st_mode
    if gid == 0 or mode & 0o060 != 0o060:   # no serial-port group to join
        return ("Your user may not open %s (only root may). Add yourself to the dialout group "
                "(sudo usermod -aG dialout $USER, then log out and back in); if it still fails, "
                "this port needs a udev rule or sudo." % device)
    if gid in os.getgroups():
        return "Your user may not open %s (its permissions: %s)." % (device, oct(mode & 0o777))
    if listed:
        return ("You are in the %s group, but this login started before you were added: log out and "
                "back in (on a Raspberry Pi, or if that isn't enough, restart) to use %s." % (group, device))
    return ("Your user may not open %s: serial ports belong to the %s group. Run this once in a "
            "terminal, then log out and back in:  sudo usermod -aG %s $USER" % (device, group, group))


def busy_hint():
    """What to close when a port is busy."""
    if WINDOWS:
        return "close PuTTY, and end any other FH-TDMA-Setup in Task Manager"
    return ("close any terminal (screen, minicom, pio device monitor) and any other FH-TDMA-Setup; "
            "on a Pi bridge stop the bridge first: sudo systemctl stop fhbridge")


# ---------------------------------------------------------------------------
# Bundled firmware. The release build puts firmware/ next to this file, with manifest.json:
# {"version": "0.33.1", "commit": "...", "boards": {"heltec_v3": {"chip": "esp32s3",
#   "images": [{"offset": "0x0", "file": "heltec_v3/bootloader.bin", "sha256": "..."}, ...]}}}

def resource_dir():
    """Folder holding firmware/: next to this file, or inside the PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return base
    return os.path.dirname(os.path.abspath(__file__))


class FirmwareError(Exception):
    pass


@dataclass
class Firmware:
    root: str
    manifest: dict = field(default_factory=dict)

    @classmethod
    def load(cls, root=None):
        root = root or os.path.join(resource_dir(), "firmware")
        path = os.path.join(root, "manifest.json")
        if not os.path.exists(path):
            return cls(root, {})
        with open(path, "r", encoding="utf-8") as f:
            return cls(root, json.load(f))

    @property
    def version(self):
        return self.manifest.get("version", "")

    def has(self, env):
        return env in self.manifest.get("boards", {})

    def images(self, env):
        """[(offset int, path)] after checking every file's SHA-256 against the manifest."""
        entry = self.manifest.get("boards", {}).get(env)
        if not entry:
            raise FirmwareError("This utility has no firmware for %s." % env)
        out = []
        for im in entry["images"]:
            path = os.path.join(self.root, im["file"])
            if not os.path.exists(path):
                raise FirmwareError("Firmware file missing: %s" % im["file"])
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            if h.hexdigest() != im["sha256"].lower():
                raise FirmwareError("Firmware file %s is damaged (SHA-256 does not match)." % im["file"])
            out.append((int(im["offset"], 0), path))
        return out


# ---------------------------------------------------------------------------
# esptool: chip check and flashing, its output streamed to a callback.

class _LineWriter(io.TextIOBase):
    """File-like object that hands each finished line (or \\r-updated line) to fn."""

    def __init__(self, fn):
        self.fn = fn
        self.buf = ""
        self.inside = False

    def write(self, s):
        if self.inside:  # fn itself printed (e.g. log=print): send that to the real console
            if sys.__stdout__:
                sys.__stdout__.write(s)
            return len(s)
        self.buf += s
        while True:
            i = min([x for x in (self.buf.find("\n"), self.buf.find("\r")) if x >= 0], default=-1)
            if i < 0:
                break
            line, self.buf = self.buf[:i], self.buf[i + 1:]
            if line.strip():
                self._emit(line.rstrip())
        return len(s)

    def _emit(self, line):
        self.inside = True
        try:
            self.fn(line)
        finally:
            self.inside = False

    def flush(self):
        if self.inside:
            return
        if self.buf.strip():
            self._emit(self.buf.rstrip())
        self.buf = ""


class Cancelled(Exception):
    pass


CANCEL = threading.Event()        # set by the Stop button; checked by every long wait
_child = {"proc": None}           # the running esptool process, if any
_child_lock = threading.Lock()


def check_cancel():
    if CANCEL.is_set():
        raise Cancelled("Stopped.")


def _esptool_command(args):
    """How to start esptool as a separate process: this program again with --esptool."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--esptool"] + list(args)
    main = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fhsetup.py")
    return [sys.executable, "-u", main, "--esptool"] + list(args)


def kill_child():
    """End the esptool process and anything it started (frees the COM port)."""
    with _child_lock:
        p = _child["proc"]
    if not p or p.poll() is not None:
        return
    try:
        if os.name == "nt":
            # /T: the PyInstaller one-file .exe runs Python in a second process
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
        else:
            # Own process group (start_new_session): the one-file build runs Python in a
            # second process, and that one holds the port, so end the whole group.
            import signal
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def run_esptool(args, log, silent_s=45):
    """Run esptool in its own process so Stop can always end it; every output line goes to
    log(). Raises Cancelled on Stop, RuntimeError on failure or silent_s without output."""
    check_cancel()
    w = _LineWriter(log)
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen(_esptool_command(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, **kw)
    with _child_lock:
        _child["proc"] = p
    last = [time.time()]
    tail = []

    def reader():
        while True:
            b = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(1)
            if not b:
                break
            last[0] = time.time()
            text = b.decode("utf-8", "replace")
            tail.append(text)
            del tail[:-20]
            w.write(text)
    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        while p.poll() is None:
            if CANCEL.is_set():
                kill_child()
                raise Cancelled("Stopped.")
            if time.time() - last[0] > silent_s:
                kill_child()
                raise RuntimeError("esptool stopped responding (nothing for %d s). Unplug the board, plug it "
                                   "back in and try again." % silent_s)
            time.sleep(0.1)
        t.join(2)
    finally:
        w.flush()
        try:
            p.stdout.close()
        except Exception:
            pass
        with _child_lock:
            _child["proc"] = None
    if p.returncode != 0:
        out = "".join(tail)
        msg = "esptool failed (exit %s)." % p.returncode
        m = re.search(r"(?:A fatal error occurred|ERROR):?\s*(.+)", out)
        if m:
            msg = m.group(1).strip()
        if "failed to connect" in out.lower():
            msg += (" Try again; if it keeps failing, hold the board's BOOT button while plugging it in "
                    "(that starts its bootloader), then try again.")
        port = args[args.index("--port") + 1] if "--port" in args else ""
        perm = port_access_problem(port) if port else ""
        if perm:
            msg += " " + perm
        elif "busy" in out.lower() or "denied" in out.lower():
            msg += " Another program has the port open: %s." % busy_hint()
        raise RuntimeError(msg)


def esptool_child(args):
    """Entry point of the child process: run esptool with stdout going to the parent."""
    if sys.stdout is None:  # windowed .exe: wire stdout to the handle the parent gave us
        try:
            sys.stdout = io.TextIOWrapper(os.fdopen(1, "wb", 0), write_through=True)
        except OSError:
            try:
                import msvcrt
                import ctypes
                h = ctypes.windll.kernel32.GetStdHandle(-11)
                sys.stdout = io.TextIOWrapper(os.fdopen(msvcrt.open_osfhandle(h, 0), "wb", 0),
                                              write_through=True)
            except Exception:
                sys.stdout = open(os.devnull, "w")
    sys.stderr = sys.stdout
    import esptool
    try:
        esptool.main(args)
    except SystemExit as e:
        sys.stdout.flush()
        os._exit(e.code if isinstance(e.code, int) else (0 if e.code is None else 1))
    except Exception as e:
        print("A fatal error occurred: %s" % e)
        sys.stdout.flush()
        os._exit(2)
    sys.stdout.flush()
    os._exit(0)


_PROGRESS_RE = re.compile(r"Writing at 0x[0-9a-f]+\.*\s*\((\d+)\s*%\)", re.I)
_CHIP_RE = re.compile(r"^Chip is (.+)$")
_MAC_RE = re.compile(r"^MAC:\s*([0-9a-f:]{17})", re.I)


def identify_chip(port, log):
    """Connect with esptool (resets the board): returns (chip id, chip text, MAC)."""
    found = {}

    def watch(line):
        log(line)
        m = _CHIP_RE.match(line.strip())
        if m:
            found["text"] = m.group(1)
        m = _MAC_RE.match(line.strip())
        if m:
            found["mac"] = m.group(1).lower()
    run_esptool(["--port", port, "--chip", "auto", "--connect-attempts", "4", "--before", "default_reset",
                 "--after", "hard_reset", "read_mac"], watch)
    text = found.get("text", "")
    return chip_from_esptool_name(text) if text else "", text, found.get("mac", "")


def flash(port, chip, images, erase_all, log, progress):
    """Write the images (bootloader, partitions, app...). Settings live in NVS, which
    this leaves alone unless erase_all. esptool checks each image's hash after writing."""
    found = {}
    files = len(images)
    done = [0]

    def watch(line):
        m = _PROGRESS_RE.search(line)
        if m:
            pct = int(m.group(1))
            progress((done[0] * 100 + pct) / files)
            if pct == 100:
                done[0] += 1
            return  # don't flood the log with progress lines
        log(line)
        m = _MAC_RE.match(line.strip())
        if m:
            found["mac"] = m.group(1).lower()
    args = ["--port", port, "--chip", chip, "--connect-attempts", "4", "--baud", "460800", "--before", "default_reset",
            "--after", "hard_reset", "write_flash", "-z"]
    if erase_all:
        args.append("--erase-all")
    for off, path in images:
        args += ["0x%x" % off, path]
    run_esptool(args, watch)
    progress(100)
    return found.get("mac", "")


# ---------------------------------------------------------------------------
# The node's terminal.

def parse_settings(text):
    """Parse the output of `set` into a dict: call, mycall, band, gps (rx, tx, pps), power."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"^(call|mycall|band|time|netmode)\s+(\S+)", line)
        if m:
            out[m.group(1)] = m.group(2)
            continue
        m = re.match(r"^gps\s+rx (-?\d+), tx (-?\d+), pps (-?\d+)", line)
        if m:
            out["gps"] = tuple(None if int(x) < 0 else int(x) for x in m.groups())
            continue
        m = re.match(r"^power\s+(-?\d+) dBm", line)
        if m:
            out["power"] = int(m.group(1))
    return out


def parse_status(text):
    out = {}
    m = re.search(r"^Firmware:\s+(\S+)", text, re.M)
    if m:
        out["firmware"] = m.group(1)
    m = re.search(r"FH-TDMA LoRa node (\S+), net", text)
    if m and "firmware" not in out:
        out["firmware"] = m.group(1)
    return out


def parse_pinscan(text, current_gps):
    """Read `pinscan` output. Returns (new gps tuple or None if no change, message)."""
    m = re.search(r"GPS data is arriving on GPIO(\d+)", text)
    if m:
        return None, "GPS found on GPIO%s, the pin already set." % m.group(1)
    m = re.search(r"use: set gps (\S+) (\S+) (\S+)", text, re.I)
    if m:
        vals = tuple(None if v.lower() in ("none", "-", "-1") else int(v) for v in m.groups())
        if tuple(vals) == tuple(current_gps or ()):
            return None, "GPS already on the right pins."
        if "swapped" in text:
            why = "GPS serial data is on the PPS pin (wires swapped)"
        else:
            why = "GPS serial data found on GPIO%s" % vals[0]
        return vals, why
    if "No busy pin found" in text:
        return None, "No GPS found sending data (fine for a node without GPS: it takes time from the net)."
    return None, "Could not read the GPS pin scan."


def fmt_pin(p):
    return "none" if p is None else str(p)


ERROR_HINTS = ("usage:", "must be", "can't", "cannot", "unknown command", "refused", "too many words",
               "is used for", "not a ", "invalid")


class Node:
    """A node's USB terminal. Opens without pulsing DTR/RTS, so the board is not reset."""

    def __init__(self, port, log=print):
        self.port = port
        self.log = log
        self.ser = None

    def open(self, wait_s=10.0):
        """Open the port, retrying while it comes back after a reset (native USB boards)."""
        t_end = time.time() + wait_s
        last = None
        while True:
            try:
                s = serial.Serial()
                s.port = self.port
                s.baudrate = BAUD
                s.timeout = 0.05
                if WINDOWS:
                    # Windows sets the lines as it opens, so both stay off.
                    s.dtr = False
                    s.rts = False
                # Linux and macOS raise both lines as the port opens; pyserial would then
                # clear DTR before RTS, and that moment (RTS alone) resets an ESP32 board.
                # Both on holds no reset, so they are left on.
                s.open()
                self.ser = s
                return
            except (serial.SerialException, OSError) as e:
                last = e
                check_cancel()
                if port_access_problem(self.port):
                    t_end = 0   # waiting won't help
                if time.time() > t_end:
                    msg = str(last)
                    perm = port_access_problem(self.port)
                    if perm:
                        raise RuntimeError("Can't open %s. %s" % (self.port, perm))
                    if "denied" in msg.lower() or "busy" in msg.lower() or "PermissionError" in msg:
                        msg += " (another program has the port open: %s)" % busy_hint()
                    raise RuntimeError("Can't open %s: %s" % (self.port, msg))
                time.sleep(0.3)

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *a):
        self.close()

    def read_for(self, quiet=0.5, max_s=3.0, until=None):
        """Read until `quiet` seconds without data, `until` appears, or max_s."""
        buf = b""
        t0 = time.time()
        last = t0
        while True:
            check_cancel()
            chunk = self.ser.read(4096)
            now = time.time()
            if chunk:
                buf += chunk
                last = now
                if until and until.encode() in buf:
                    # take what follows the match too
                    time.sleep(0.1)
                    buf += self.ser.read(4096)
                    break
            elif buf and now - last > quiet:
                break
            if now - t0 > max_s:
                break
        return buf.decode("utf-8", "replace")

    def wake(self):
        """Leave text mode, clear any half-typed line, drop old output."""
        self.ser.write(b"\x03\r\n")
        self.read_for(quiet=0.3, max_s=1.0)
        self.ser.reset_input_buffer()

    def command(self, line, quiet=0.5, max_s=4.0, until=None):
        self.ser.reset_input_buffer()
        self.ser.write((line + "\r\n").encode())
        out = self.read_for(quiet=quiet, max_s=max_s, until=until)
        # strip the echoed command and the prompt
        lines = [l for l in out.replace("\r", "").split("\n")]
        clean = [l for l in lines if l.strip() not in ("", ">", "> " + line, line, "> ")]
        clean = [l[2:] if l.startswith("> ") else l for l in clean]
        return "\n".join(clean)

    def checked(self, line, **kw):
        """Send a command; raise if the node refuses it."""
        out = self.command(line, **kw)
        low = out.lower()
        for h in ERROR_HINTS:
            if h in low:
                raise RuntimeError("Node refused '%s': %s" % (line, out.strip()))
        return out

    def wait_boot(self, max_s=15.0):
        """After a reset: wait for the boot banner, or for the terminal to answer a probe.
        A native-USB board (XIAO) drops off USB while it restarts: reopen it."""
        t0 = time.time()
        buf = ""
        last_probe = t0
        while time.time() - t0 < max_s:
            check_cancel()
            try:
                chunk = self.ser.read(4096)
            except (serial.SerialException, OSError):
                self.close()
                time.sleep(0.5)
                self.open(wait_s=max(1.0, max_s - (time.time() - t0)))
                continue
            if chunk:
                buf += chunk.decode("utf-8", "replace")
                if "Type help." in buf or ("\n> " in buf and time.time() - last_probe < 1.5):
                    time.sleep(0.3)
                    return buf
            now = time.time()
            if now - t0 > 3.0 and now - last_probe > 2.0:
                try:
                    self.ser.write(b"\r\n")
                except (serial.SerialException, OSError):
                    pass
                last_probe = now
        return buf

    def read_info(self):
        self.wake()
        st = parse_status(self.command("status", quiet=0.6))
        st.update(parse_settings(self.command("set", quiet=0.6)))
        return st


# ---------------------------------------------------------------------------
# Remember which call sign went on which board, to catch a call used twice.

def registry_path():
    if WINDOWS:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        old = os.path.join(os.path.expanduser("~"), "FH-TDMA-Setup", "nodes.json")
        if os.path.exists(old):   # where versions before Linux support kept it
            return old
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "FH-TDMA-Setup", "nodes.json")


class Registry:
    def __init__(self, path=None):
        self.path = path or registry_path()
        self.nodes = {}   # mycall -> {"mac":..., "net":..., "env":..., "when":...}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.nodes = json.load(f).get("nodes", {})
        except (OSError, ValueError):
            pass

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"nodes": self.nodes}, f, indent=1, sort_keys=True)

    def conflict(self, mycall, mac):
        """Another board already given this call? Returns its record, else None."""
        rec = self.nodes.get(mycall.upper())
        if not rec:
            return None
        if mac and rec.get("mac") and rec["mac"] == mac:
            return None
        return rec

    def remember(self, mycall, mac, net, env):
        mycall = mycall.upper()
        if mac:  # one call per board: forget this board's old call
            for k in [k for k, v in self.nodes.items() if v.get("mac") == mac and k != mycall]:
                del self.nodes[k]
        self.nodes[mycall] = {"mac": mac, "net": net.upper(), "env": env,
                              "when": time.strftime("%Y-%m-%d %H:%M")}
        self.save()

    def suggest(self, net, mac=""):
        """Next free NET-n call sign (or the one this board already has)."""
        net = net.upper()
        if mac:
            for k, v in self.nodes.items():
                if v.get("mac") == mac and v.get("net") == net:
                    return k
        used = set(self.nodes)
        for n in range(1, 100):
            c = "%s-%d" % (net, n)
            if len(c) <= 8 and c not in used:
                return c
        return net[:8]
