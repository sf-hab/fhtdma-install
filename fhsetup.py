"""FH-TDMA Setup Utility: flash and configure an FH-TDMA LoRa node from Windows or Linux.

    1. Select hardware   2. Configure network   3. Configure node   4. Program device

Run from source:  py -m pip install pyserial esptool==4.8.1   then   py fhsetup.py
The Windows build (FH-TDMA-Setup.exe) and the Linux builds (FH-TDMA-Setup-linux-*.tar.gz)
bundle Python, esptool and the firmware.
"""

import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from tkinter import font as tkfont

import fhcore as core

APP_TITLE = "FH-TDMA Setup Utility"
GPS_AUTO = "Automatic detection (scan the pins after flashing)"
GPS_DEFAULT = "Board default pins"
GPS_KEEP = "Keep the board's current pins"
GPS_CUSTOM = "Custom pins"


class App:
    def __init__(self, root):
        self.root = root
        self.fw = core.Firmware.load()
        self.reg = core.Registry()
        self.ports = []
        self.info = {}        # what the node told us (firmware, call, mycall, band, gps)
        self.mac = ""
        self.busy = False
        self.q = queue.Queue()
        self.port_lock = threading.Lock()   # one user of the serial port at a time

        root.title(APP_TITLE)
        root.minsize(640, 600)
        try:
            root.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
        except tk.TclError:
            pass
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():   # Linux: Tk's plainer default theme looks dated
            style.theme_use("clam")
        ui = "Segoe UI" if core.WINDOWS else tkfont.nametofont("TkDefaultFont").actual("family")
        mono = "Consolas" if core.WINDOWS else tkfont.nametofont("TkFixedFont").actual("family")
        style.configure("Title.TLabel", font=(ui, 15, "bold"))
        style.configure("Step.TLabelframe.Label", font=(ui, 10, "bold"))
        style.configure("Big.TButton", font=(ui, 10, "bold"), padding=(14, 6))
        style.configure("Dim.TLabel", foreground="#555")
        style.configure("Good.TLabel", foreground="#1a7f37")
        style.configure("Bad.TLabel", foreground="#b42318")

        outer = ttk.Frame(root, padding=12)
        outer.pack(fill="both", expand=True)
        head = ttk.Frame(outer)
        head.pack(fill="x")
        ttk.Label(head, text=APP_TITLE, style="Title.TLabel").pack(side="left")
        fwtxt = ("Firmware %s" % self.fw.version) if self.fw.version else "No firmware bundled"
        ttk.Label(head, text=fwtxt, style="Dim.TLabel").pack(side="right")

        self._build_hardware(outer)
        self._build_network(outer)
        self._build_node(outer)
        self._build_program(outer)

        logf = ttk.Frame(outer)
        logf.pack(fill="both", expand=True, pady=(8, 0))
        self.log_box = scrolledtext.ScrolledText(logf, height=8, font=(mono, 9), state="disabled",
                                                 wrap="word")
        self.log_box.pack(fill="both", expand=True)

        self.refresh_ports()
        self.root.after(100, self._pump)
        root.protocol("WM_DELETE_WINDOW", self.quit)

    def quit(self):
        """Closing the window ends everything, esptool included, so no port stays held."""
        core.CANCEL.set()
        core.kill_child()
        try:
            self.root.destroy()
        finally:
            os._exit(0)

    def stop(self):
        if not self.busy:
            return
        core.CANCEL.set()
        core.kill_child()
        self.say("Stopping...")

    # ---- layout ---------------------------------------------------------

    def _step(self, parent, title):
        f = ttk.LabelFrame(parent, text=title, padding=(10, 6), style="Step.TLabelframe")
        f.pack(fill="x", pady=(8, 0))
        f.columnconfigure(1, weight=1)
        return f

    def _build_hardware(self, parent):
        f = self._step(parent, "1. Select hardware")
        ttk.Label(f, text="USB port").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.port_var = tk.StringVar()
        self.port_cb = ttk.Combobox(f, textvariable=self.port_var, state="readonly", width=48)
        self.port_cb.grid(row=0, column=1, sticky="we")
        self.port_cb.bind("<<ComboboxSelected>>", lambda e: self.port_changed())
        bf = ttk.Frame(f)
        bf.grid(row=0, column=2, padx=(8, 0))
        ttk.Button(bf, text="Refresh", command=self.refresh_ports).pack(side="left")
        self.all_ports = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Show all serial ports", variable=self.all_ports,
                        command=self.refresh_ports).grid(row=1, column=1, sticky="w")

        ttk.Label(f, text="Board").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.board_var = tk.StringVar()
        self.board_cb = ttk.Combobox(f, textvariable=self.board_var, state="readonly", width=48)
        self.board_cb.grid(row=2, column=1, sticky="we", pady=(6, 0))
        self.board_cb.bind("<<ComboboxSelected>>", lambda e: self.board_changed())
        self.ident_btn = ttk.Button(f, text="Identify", command=self.identify)
        self.ident_btn.grid(row=2, column=2, padx=(8, 0), pady=(6, 0))
        self.hw_msg = ttk.Label(f, text="", style="Dim.TLabel", wraplength=560, justify="left")
        self.hw_msg.grid(row=3, column=1, columnspan=2, sticky="w", pady=(4, 0))

    def _build_network(self, parent):
        f = self._step(parent, "2. Configure network  (the same on every node of the net)")
        ttk.Label(f, text="Network call sign").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.net_var = tk.StringVar()
        e = ttk.Entry(f, textvariable=self.net_var, width=14)
        e.grid(row=0, column=1, sticky="w")
        self.net_var.trace_add("write", lambda *a: self.net_changed())
        ttk.Label(f, text="Operating band").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.band_var = tk.StringVar(value="915")
        self.band_frame = ttk.Frame(f)
        self.band_frame.grid(row=1, column=1, columnspan=2, sticky="w", pady=(6, 0))
        self.band_buttons = {}
        for b in ("915", "33cm", "70cm"):
            rb = ttk.Radiobutton(self.band_frame, text=core.BAND_LABELS[b], value=b, variable=self.band_var)
            rb.pack(side="left", padx=(0, 12))
            self.band_buttons[b] = rb
        ttk.Label(f, text="Max TX power").grid(row=2, column=0, sticky="w", pady=(6, 0))
        pf = ttk.Frame(f)
        pf.grid(row=2, column=1, sticky="w", pady=(6, 0))
        self.power_var = tk.StringVar(value="")
        self.power_sb = ttk.Spinbox(pf, from_=-9, to=22, textvariable=self.power_var, width=5)
        self.power_sb.pack(side="left")
        self.power_hint = ttk.Label(pf, text="dBm  (blank = keep the board's setting)", style="Dim.TLabel")
        self.power_hint.pack(side="left", padx=(6, 0))

    def _build_node(self, parent):
        f = self._step(parent, "3. Configure node  (different on every node)")
        ttk.Label(f, text="Node call sign").grid(row=0, column=0, sticky="w", padx=(0, 8))
        nf = ttk.Frame(f)
        nf.grid(row=0, column=1, sticky="w")
        self.my_var = tk.StringVar()
        ttk.Entry(nf, textvariable=self.my_var, width=14).pack(side="left")
        ttk.Button(nf, text="Suggest", command=self.suggest_call).pack(side="left", padx=(8, 0))
        self.my_hint = ttk.Label(nf, text="unique on the net, 1-8 characters", style="Dim.TLabel")
        self.my_hint.pack(side="left", padx=(8, 0))

        ttk.Label(f, text="GPS").grid(row=1, column=0, sticky="w", pady=(6, 0))
        gf = ttk.Frame(f)
        gf.grid(row=1, column=1, columnspan=2, sticky="w", pady=(6, 0))
        self.gps_var = tk.StringVar(value=GPS_AUTO)
        self.gps_cb = ttk.Combobox(gf, textvariable=self.gps_var, state="readonly", width=44,
                                   values=[GPS_AUTO, GPS_DEFAULT, GPS_KEEP, GPS_CUSTOM])
        self.gps_cb.pack(side="left")
        self.gps_cb.bind("<<ComboboxSelected>>", lambda e: self.gps_changed())
        self.pins_frame = ttk.Frame(f)
        self.pins_frame.grid(row=2, column=1, columnspan=2, sticky="w", pady=(4, 0))
        self.pin_vars = []
        for lbl in ("RX GPIO (from GPS TX)", "TX GPIO (to GPS RX)", "PPS GPIO"):
            ttk.Label(self.pins_frame, text=lbl, style="Dim.TLabel").pack(side="left", padx=(0, 4))
            v = tk.StringVar()
            ttk.Entry(self.pins_frame, textvariable=v, width=5).pack(side="left", padx=(0, 10))
            self.pin_vars.append(v)
        self.gps_hint = ttk.Label(f, text="", style="Dim.TLabel", wraplength=560, justify="left")
        self.gps_hint.grid(row=3, column=1, columnspan=2, sticky="w")

    def _build_program(self, parent):
        f = self._step(parent, "4. Program device")
        self.fw_msg = ttk.Label(f, text="")
        self.fw_msg.grid(row=0, column=0, columnspan=3, sticky="w")
        self.do_flash = tk.BooleanVar(value=True)
        self.do_erase = tk.BooleanVar(value=False)
        opts = ttk.Frame(f)
        opts.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.flash_cb = ttk.Checkbutton(opts, text="Flash firmware", variable=self.do_flash,
                                        command=self.update_fw_msg)
        self.flash_cb.pack(side="left")
        ttk.Checkbutton(opts, text="Erase all saved settings first", variable=self.do_erase,
                        command=self.update_fw_msg).pack(side="left", padx=(16, 0))
        row = ttk.Frame(f)
        row.grid(row=2, column=0, columnspan=3, sticky="we", pady=(8, 0))
        f.columnconfigure(0, weight=1)
        self.go_btn = ttk.Button(row, text="Flash firmware", style="Big.TButton", command=self.program)
        self.go_btn.pack(side="left")
        self.stop_btn = ttk.Button(row, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        self.prog = ttk.Progressbar(row, mode="determinate", maximum=100)
        self.prog.pack(side="left", fill="x", expand=True, padx=(12, 0))
        self.state_msg = ttk.Label(f, text="", wraplength=600, justify="left")
        self.state_msg.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # ---- helpers ----------------------------------------------------------

    def log(self, text):
        self.q.put(("log", text))

    def ui(self, fn, *a):
        self.q.put(("call", (fn, a)))

    def _pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.log_box.configure(state="normal")
                    self.log_box.insert("end", val + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                else:
                    fn, a = val
                    fn(*a)
        except queue.Empty:
            pass
        self.root.after(60, self._pump)

    def run_bg(self, fn, done=None):
        if self.busy:
            return
        core.CANCEL.clear()
        self.set_busy(True)

        def body():
            err = None
            try:
                fn()
            except core.Cancelled as e:
                err = e
                self.log("Stopped.")
            except Exception as e:  # report every failure in the window
                err = e
                self.log("ERROR: %s" % e)
            self.ui(self.set_busy, False)
            if done:
                self.ui(done, err)
        threading.Thread(target=body, daemon=True).start()

    def set_busy(self, b):
        self.busy = b
        st = "disabled" if b else "normal"
        for w in (self.go_btn, self.ident_btn):
            w.configure(state=st)
        self.stop_btn.configure(state="normal" if b else "disabled")
        self.root.configure(cursor="watch" if b else "")

    def take_port(self):
        """Wait (Stop-able) for a background read of the board to let go of the port."""
        t0 = time.time()
        while not self.port_lock.acquire(timeout=0.2):
            core.check_cancel()
            if time.time() - t0 > 20:
                raise RuntimeError("The port is still busy reading the board. Unplug it, plug it back in and "
                                   "press Refresh.")

    def board(self):
        name = self.board_var.get()
        for b in core.BOARDS:
            if b.name == name:
                return b
        return None

    def port(self):
        i = self.port_cb.current()
        return self.ports[i] if 0 <= i < len(self.ports) else None

    def say(self, text, style=""):
        self.state_msg.configure(text=text, style=style or "TLabel")

    # ---- step 1 -----------------------------------------------------------

    def refresh_ports(self):
        self.ports = core.list_ports(all_ports=self.all_ports.get())
        labels = ["%s  -  %s" % (p.device, p.chip_label()) for p in self.ports]
        self.port_cb["values"] = labels
        if self.ports:
            self.port_cb.current(0)
        else:
            self.port_var.set("")
        self.port_changed()

    def port_changed(self):
        p = self.port()
        self.info = {}
        self.mac = ""
        if not p:
            self.board_cb["values"] = [b.name for b in core.BOARDS]
            self.hw_msg.configure(text="No board found. Plug one in by USB and press Refresh "
                                       "(or tick Show all serial ports).", style="Dim.TLabel")
            self.update_fw_msg()
            return
        cands = p.candidates()
        others = [b for b in core.BOARDS if b not in cands]
        self.board_cb["values"] = [b.name for b in cands + others]
        if cands and self.board() not in cands:
            self.board_var.set(cands[0].name)
        self.board_changed()
        if len(cands) > 1:
            self.hw_msg.configure(text="%s on %s. Several boards use this USB chip: check the board "
                                       "type, or press Identify to read the chip." % (p.chip_label(), p.device))
        else:
            self.hw_msg.configure(text="Detected %s on %s." % (p.chip_label(), p.device))
        self.hw_msg.configure(style="Dim.TLabel")
        perm = core.port_access_problem(p.device)
        if perm:   # Linux: not in the dialout group yet
            self.hw_msg.configure(text=perm, style="Bad.TLabel")
            return
        self.read_node_quietly()

    def read_node_quietly(self):
        """Ask a node already running FH-TDMA firmware for its settings (no reset)."""
        p = self.port()
        if not p or self.busy or not p.candidates():
            return  # only ports with a known board's USB ID: others (Bluetooth...) can hang on open
        dev = p.device

        def work():
            if not self.port_lock.acquire(timeout=0.5):
                return
            try:
                with core.Node(dev, self.log) as n:
                    info = n.read_info()
            except Exception as e:
                info = {"error": str(e)}
            finally:
                self.port_lock.release()
            self.ui(self.got_info, dev, info)
        threading.Thread(target=work, daemon=True).start()

    def got_info(self, dev, info):
        p = self.port()
        if not p or p.device != dev:
            return
        if info.get("error"):
            self.hw_msg.configure(text=self.hw_msg.cget("text") + "  " + info["error"])
            return
        if not info.get("firmware") and not info.get("call"):
            self.hw_msg.configure(text=self.hw_msg.cget("text") +
                                  "  No FH-TDMA firmware answered (new board, or another program).")
            return
        self.info = info
        parts = ["FH-TDMA firmware %s is on it" % info.get("firmware", "?")]
        if info.get("call"):
            parts.append("net %s" % info["call"])
        if info.get("mycall"):
            parts.append("node %s" % info["mycall"])
        if info.get("band"):
            parts.append("band %s" % info["band"])
        self.hw_msg.configure(text=self.hw_msg.cget("text") + "  " + ", ".join(parts) + ".")
        if info.get("call") and info["call"] != "NOCALL" and not self.net_var.get():
            self.net_var.set(info["call"])
        my = info.get("mycall", "")
        if my and not my.startswith("N-") and not self.my_var.get():
            self.my_var.set(my)
        b = self.board()
        if b and info.get("band") in b.bands:
            self.band_var.set(info["band"])
        if info.get("power") is not None and not self.power_var.get():
            self.power_var.set(str(info["power"]))
        if info.get("gps"):
            self.gps_var.set(GPS_KEEP)
            self.gps_changed()

    def board_changed(self):
        b = self.board()
        if not b:
            return
        for band, rb in self.band_buttons.items():
            rb.configure(state="normal" if band in b.bands else "disabled")
        if self.band_var.get() not in b.bands:
            self.band_var.set(b.bands[0])
        if b.radio == "SX1262":
            self.power_sb.configure(from_=-9, to=22)
            self.power_hint.configure(text="dBm, -9 to 22  (blank = keep the board's setting)")
        else:
            self.power_sb.configure(from_=2, to=17)
            self.power_hint.configure(text="dBm, 2 to 17  (blank = keep the board's setting)")
        self.gps_changed()
        self.update_fw_msg()

    def identify(self):
        p = self.port()
        if not p:
            return
        dev = p.device
        self.say("Reading the chip (the board restarts)...")

        def work():
            self.take_port()
            try:
                chip, text, mac = core.identify_chip(dev, self.log)
            finally:
                self.port_lock.release()
            self.ui(self.identified, chip, text, mac)
        self.run_bg(work, done=lambda err: err and self.say(
            "Stopped." if isinstance(err, core.Cancelled) else "Could not read the chip: %s" % err, "Bad.TLabel"))

    def identified(self, chip, text, mac):
        self.mac = mac
        p = self.port()
        fits = [b for b in (p.candidates() if p else core.BOARDS) if b.chip == chip] or \
            [b for b in core.BOARDS if b.chip == chip]
        msg = "Chip: %s, MAC %s." % (text or chip, mac or "?")
        if fits:
            if self.board() not in fits:
                self.board_var.set(fits[0].name)
                self.board_changed()
            if len(fits) > 1:
                msg += " Boards with this chip: " + "; ".join(b.name for b in fits) + ". Pick yours."
            else:
                msg += " That is a %s." % fits[0].name
        else:
            msg += " No supported board uses this chip."
        self.hw_msg.configure(text=msg)
        self.say("")
        rec = [k for k, v in self.reg.nodes.items() if v.get("mac") == mac]
        if rec and not self.my_var.get():
            self.my_var.set(rec[0])
        self.read_node_quietly()

    # ---- steps 2 and 3 ------------------------------------------------------

    def net_changed(self):
        pass

    def suggest_call(self):
        net = self.net_var.get().strip().upper()
        if not net:
            messagebox.showinfo(APP_TITLE, "Enter the network call sign first.")
            return
        self.my_var.set(self.reg.suggest(net.split("-")[0], self.mac))

    def gps_changed(self):
        b = self.board()
        mode = self.gps_var.get()
        show = mode == GPS_CUSTOM
        for child in self.pins_frame.winfo_children():
            child.configure(state="normal" if show else "disabled")
        if b and (mode == GPS_CUSTOM and not any(v.get() for v in self.pin_vars)):
            src = self.info.get("gps") or b.gps
            for v, p in zip(self.pin_vars, src):
                v.set(core.fmt_pin(p))
        if not b:
            return
        dflt = "rx %s, tx %s, pps %s" % tuple(core.fmt_pin(p) for p in b.gps)
        if mode == GPS_AUTO:
            txt = ("The node watches its free pins for GPS data for 3 s and the GPS pins are set to "
                   "match (board default: %s). A node without GPS takes time from the net." % dflt)
        elif mode == GPS_DEFAULT:
            txt = "GPIO numbers %s." % dflt
        elif mode == GPS_KEEP:
            cur = self.info.get("gps")
            txt = ("Now %s." % ("rx %s, tx %s, pps %s" % tuple(core.fmt_pin(p) for p in cur))
                   if cur else "Whatever the board has saved (the default on a new board: %s)." % dflt)
        else:
            txt = "GPIO numbers, not header pin numbers. TX and PPS can be none."
        self.gps_hint.configure(text=txt)

    # ---- step 4 -------------------------------------------------------------

    def update_fw_msg(self):
        b = self.board()
        flash = self.do_flash.get()
        self.go_btn.configure(text="Flash firmware" if flash else "Apply settings")
        if not flash:
            self.fw_msg.configure(text="Settings only: the firmware on the board stays as it is.",
                                  style="Dim.TLabel")
            return
        if not self.fw.version:
            self.fw_msg.configure(text="This copy of the utility has no firmware bundled. Untick Flash "
                                       "firmware to change settings only.", style="Bad.TLabel")
            return
        if not b or not self.fw.has(b.env):
            self.fw_msg.configure(text="No firmware for this board in this utility.", style="Bad.TLabel")
            return
        try:
            self.fw.images(b.env)
            ok = True
        except core.FirmwareError as e:
            self.fw_msg.configure(text=str(e), style="Bad.TLabel")
            return
        if ok:
            keep = ("all saved settings are erased" if self.do_erase.get()
                    else "the board's saved settings are kept")
            self.fw_msg.configure(text="\u2713 Firmware %s for %s (build %s) bundled and verified; %s."
                                  % (self.fw.version, b.env, self.fw.manifest.get("commit", "?")[:7], keep),
                                  style="Good.TLabel")

    def collect(self):
        """Read and check the form. Returns a plan dict or None (after telling the user)."""
        p, b = self.port(), self.board()
        if not p:
            messagebox.showerror(APP_TITLE, "Pick the board's USB port.")
            return None
        if not b:
            messagebox.showerror(APP_TITLE, "Pick the board type.")
            return None
        net = self.net_var.get().strip().upper()
        my = self.my_var.get().strip().upper()
        band = self.band_var.get()
        if not core.valid_net_call(net):
            messagebox.showerror(APP_TITLE, "The network call sign must be 1-10 characters, no spaces.")
            return None
        if not core.valid_node_call(my):
            messagebox.showerror(APP_TITLE, "The node call sign must be 1-8 characters, no spaces "
                                            "(e.g. %s-1)." % net[:5])
            return None
        if band not in b.bands:
            messagebox.showerror(APP_TITLE, "%s can't use the %s band." % (b.name, band))
            return None
        if band != "915" and not core.looks_like_call(my):
            if not messagebox.askyesno(APP_TITLE, "%s doesn't look like an amateur call sign. On %s a "
                                       "node without one won't transmit. Continue anyway?" % (my, band)):
                return None
        power = None
        if self.power_var.get().strip():
            try:
                power = int(self.power_var.get())
            except ValueError:
                messagebox.showerror(APP_TITLE, "Max TX power must be a whole number of dBm.")
                return None
            lo, hi = (-9, 22) if b.radio == "SX1262" else (2, 17)
            if not lo <= power <= hi:
                messagebox.showerror(APP_TITLE, "%s power must be %d to %d dBm." % (b.radio, lo, hi))
                return None
        gps_mode = self.gps_var.get()
        pins = None
        if gps_mode == GPS_DEFAULT:
            pins = b.gps
        elif gps_mode == GPS_CUSTOM:
            try:
                vals = [v.get().strip().lower() for v in self.pin_vars]
                pins = tuple(None if s in ("", "none", "-") else int(s) for s in vals)
            except ValueError:
                messagebox.showerror(APP_TITLE, "GPS pins must be GPIO numbers (or none for TX and PPS).")
                return None
            if pins[0] is None:
                messagebox.showerror(APP_TITLE, "The GPS RX pin (wired to the GPS TX) is needed.")
                return None
        if self.do_flash.get():
            try:
                images = self.fw.images(b.env)
            except core.FirmwareError as e:
                messagebox.showerror(APP_TITLE, str(e))
                return None
        else:
            images = None
        if self.do_erase.get() and self.do_flash.get():
            if not messagebox.askyesno(APP_TITLE, "Erase everything saved on the board (call signs, GPS "
                                       "pins, all settings) before flashing?"):
                return None
        rec = self.reg.conflict(my, self.mac)
        if rec and not (self.info.get("mycall", "").upper() == my):
            if not messagebox.askyesno(APP_TITLE, "%s was already given to another board (%s, net %s, %s). "
                                       "Two boards must never share a node call sign.\n\nUse it for this "
                                       "board anyway?" % (my, rec.get("env", "?"), rec.get("net", "?"),
                                                          rec.get("when", "?"))):
                return None
        return dict(port=p.device, board=b, net=net, mycall=my, band=band, power=power,
                    gps_mode=gps_mode, pins=pins, images=images, erase=self.do_erase.get())

    def program(self):
        plan = self.collect()
        if not plan:
            return
        self.prog["value"] = 0
        self.say("Working... (close %s or any terminal on %s first)"
                 % ("PuTTY" if core.WINDOWS else "screen, minicom", plan["port"]))
        def work():
            self.take_port()
            try:
                self.do_program(plan)
            finally:
                self.port_lock.release()
        self.run_bg(work, done=self.program_done)

    def program_done(self, err):
        if isinstance(err, core.Cancelled):
            self.say("Stopped. The port is free again; press the button to start over.", "Bad.TLabel")
        elif err:
            self.say("Not finished: %s" % err, "Bad.TLabel")

    def progress(self, pct):
        self.ui(self.prog.configure, {"value": pct})

    def do_program(self, plan):
        b = plan["board"]
        port = plan["port"]
        log = self.log
        mac = self.mac
        flashed = False
        if plan["images"]:
            log("Firmware %s for %s: %d files, SHA-256 verified." % (self.fw.version, b.env, len(plan["images"])))
            self.ui(self.say, "Checking the chip...")
            chip, text, mac2 = core.identify_chip(port, log)
            mac = mac2 or mac
            if chip and chip != b.chip:
                raise RuntimeError("This board has an %s, but %s firmware is for %s. Pick the right board in "
                                   "step 1." % (text or chip, b.name, core.CHIP_NAMES.get(b.chip, b.chip)))
            self.ui(self.say, "Flashing firmware %s... do not unplug the board." % self.fw.version)
            core.flash(port, b.chip, plan["images"], plan["erase"], log, self.progress)
            log("Firmware written and verified.")
            flashed = True
            time.sleep(1.0)

        self.ui(self.say, "Configuring the node...")
        need_reboot = False
        with core.Node(port, log) as n:
            if flashed:
                n.wait_boot()
            info = n.read_info()
            if not info.get("firmware") and not info.get("call"):
                time.sleep(2)
                info = n.read_info()
            if not info.get("firmware") and not info.get("call"):
                raise RuntimeError("The board doesn't answer like an FH-TDMA node. Flash the firmware first "
                                   "(tick Flash firmware).")
            log("Node: firmware %s, net %s, node %s, band %s" % (info.get("firmware", "?"), info.get("call", "?"),
                                                                 info.get("mycall", "?"), info.get("band", "?")))

            def setcmd(cmd):
                log("> " + cmd)
                out = n.checked(cmd)
                if out.strip():
                    log(out.strip())

            if info.get("call", "").upper() != plan["net"]:
                setcmd("set call %s" % plan["net"])
            if info.get("band") != plan["band"]:
                setcmd("set band %s" % plan["band"])
                need_reboot = True
            if info.get("mycall", "").upper() != plan["mycall"]:
                setcmd("set mycall %s" % plan["mycall"])
            if plan["power"] is not None and info.get("power") != plan["power"]:
                setcmd("set power %d" % plan["power"])

            cur = info.get("gps")
            if plan["pins"] is not None and tuple(plan["pins"]) != tuple(cur or ()):
                setcmd("set gps %s" % " ".join(core.fmt_pin(p) for p in plan["pins"]))
                need_reboot = True
            elif plan["gps_mode"] == GPS_AUTO:
                self.ui(self.say, "Looking for the GPS on the board's pins (3 s)...")
                log("> pinscan")
                out = n.command("pinscan", quiet=1.0, max_s=8.0, until="PPS shows")
                new, why = core.parse_pinscan(out, cur)
                log("GPS: " + why)
                if new:
                    setcmd("set gps %s" % " ".join(core.fmt_pin(p) for p in new))
                    need_reboot = True

            if need_reboot:
                log("> reboot")
                self.ui(self.say, "Restarting the node...")
                n.ser.write(b"reboot\r\n")
                time.sleep(0.3)
                n.wait_boot()
            info = n.read_info()

        problems = []
        if info.get("call", "").upper() != plan["net"]:
            problems.append("net call is %s" % info.get("call"))
        if info.get("mycall", "").upper() != plan["mycall"]:
            problems.append("node call is %s" % info.get("mycall"))
        if info.get("band") != plan["band"]:
            problems.append("band is %s" % info.get("band"))
        summary = "%s: firmware %s, net %s, node %s, band %s, GPS rx %s tx %s pps %s." % (
            port, info.get("firmware", "?"), info.get("call", "?"), info.get("mycall", "?"), info.get("band", "?"),
            *(core.fmt_pin(p) for p in (info.get("gps") or (None, None, None))))
        log(summary)
        if problems:
            raise RuntimeError("Check the node: " + ", ".join(problems))
        self.reg.remember(plan["mycall"], mac, plan["net"], b.env)
        self.info = info
        self.ui(self.say, "\u2713 Done. " + summary + " Plug in the next board and press Refresh.",
                "Good.TLabel")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--esptool":   # child process that runs esptool
        core.esptool_child(sys.argv[2:])
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
