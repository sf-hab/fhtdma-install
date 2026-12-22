"""A pretend FH-TDMA node on a Linux pseudo-terminal, for testing the setup utility
without hardware. It answers status, set, set <key> <value>, pinscan and reboot the
way the firmware's terminal does (same wording for the lines the utility reads).

    python sim_node.py          prints the device path, then serves until killed
"""

import os
import pty
import threading
import time
import tty


class SimNode:
    def __init__(self, gps_on=7, fw="0.33.1"):
        self.master, slave = pty.openpty()
        tty.setraw(slave)
        self.path = os.ttyname(slave)
        self.slave = slave
        self.fw = fw
        self.gps_on = gps_on          # GPIO the pretend GPS TX wire is on (None = no GPS)
        self.s = {"call": "NOCALL", "mycall": "N-1A2B", "band": "915", "power": 2,
                  "gps": [1, -1, 7]}
        self.log = []
        threading.Thread(target=self._run, daemon=True).start()

    def out(self, text):
        os.write(self.master, text.replace("\n", "\r\n").encode())

    def _run(self):
        buf = b""
        while True:
            try:
                b = os.read(self.master, 1024)
            except OSError:
                return
            for c in b:
                if c == 3:
                    buf = b""
                    self.out("\n> ")
                elif c in (13, 10):
                    if buf:
                        line = buf.decode()
                        buf = b""
                        self.out("\n")
                        self.log.append(line)
                        self.handle(line)
                        self.out("> ")
                else:
                    buf += bytes([c])
                    self.out(chr(c))

    def handle(self, line):
        w = line.split()
        s = self.s
        if w == ["status"]:
            self.out("Firmware:  %s\nNet call:  %s (tag 0x3A)\nTime src:  none\n" % (self.fw, s["call"]))
        elif w == ["set"]:
            self.out("  call      %s\n  group     off (independent hopping from the net call)\n"
                     "  mycall    %s\n  band      %s\n  netmode   managed\n"
                     "  power     %d dBm max, adaptive on (margin 15 dB)\n  time      auto\n"
                     "  gps       rx %d, tx %d, pps %d  (-1 = not wired)\n"
                     % (s["call"], s["mycall"], s["band"], s["power"], *s["gps"]))
        elif len(w) == 3 and w[0] == "set" and w[1] == "call":
            if len(w[2]) > 10:
                self.out("call sign must be 1-10 characters\n")
            else:
                s["call"] = w[2].upper()
        elif len(w) == 3 and w[0] == "set" and w[1] == "mycall":
            s["mycall"] = w[2].upper()
        elif len(w) == 3 and w[0] == "set" and w[1] == "band":
            if w[2] not in ("915", "33cm", "70cm"):
                self.out("usage: set band 915|33cm|70cm\n")
            else:
                s["band"] = w[2]
                self.out("Band %s saved; type reboot to use it.\n" % w[2])
        elif len(w) == 3 and w[0] == "set" and w[1] == "power":
            s["power"] = int(w[2])
        elif len(w) >= 3 and w[0] == "set" and w[1] == "gps":
            p = [-1 if x == "none" else int(x) for x in w[2:5]]
            while len(p) < 3:
                p.append(s["gps"][len(p)])
            s["gps"] = p
            self.out("GPS pins: rx %d, tx %d, pps %d. Saved; type reboot to use them.\n" % tuple(p))
        elif w == ["pinscan"]:
            self.out("Watching free GPIOs for 3 s...\n")
            time.sleep(0.5)
            rx, tx, pps = s["gps"]
            txs = "none" if tx < 0 else str(tx)
            if self.gps_on is None:
                self.out("No busy pin found. A GPS sends data every second, so its TX isn't on any of these pins.\n")
            elif self.gps_on == rx:
                self.out("GPS data is arriving on GPIO%d, the gps rx pin now: the GPS TX wire is right.\n" % rx)
            elif self.gps_on == pps:
                self.out("Serial data is on GPIO%d, the PPS pin: the GPS TX and PPS wires look swapped.\n" % pps)
                self.out("Swap the two wires, or keep them and use: set gps %d %s %d\n" % (pps, txs, rx))
            else:
                self.out("GPS TX looks like GPIO%d (serial data makes hundreds of edges). Use: set gps %d %s %d\n"
                         % (self.gps_on, self.gps_on, txs, pps))
            self.out("PPS shows 2 edges per second, and only once the GPS has a fix. Reboot after changing pins.\n")
        elif w == ["reboot"]:
            self.out("Rebooting...\n")
            time.sleep(0.8)
            self.out("\nFH-TDMA LoRa node %s, net %s, %s (ID 0). Type help.\n" % (self.fw, s["call"], s["mycall"]))
        elif w:
            self.out("Unknown command '%s'. Type help.\n" % w[0])


if __name__ == "__main__":
    n = SimNode()
    print(n.path, flush=True)
    while True:
        time.sleep(1)
