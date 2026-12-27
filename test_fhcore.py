"""Host tests for the setup utility's core (no hardware).  python test_fhcore.py"""

import hashlib
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fhcore as core  # noqa: E402

# The firmware source tree (platformio.ini, include/config.h), for the checks that the
# board list matches it. Set FHTDMA_FIRMWARE_DIR to run them; skipped otherwise.
FW_DIR = os.environ.get("FHTDMA_FIRMWARE_DIR", "")
HAVE_FW = bool(FW_DIR) and os.path.exists(os.path.join(FW_DIR, "platformio.ini"))


class Boards(unittest.TestCase):
    @unittest.skipUnless(HAVE_FW, "FHTDMA_FIRMWARE_DIR not set")
    def test_every_env_is_in_platformio_ini(self):
        with open(os.path.join(FW_DIR, "platformio.ini"), encoding="utf-8") as f:
            envs = set(re.findall(r"^\[env:(\w+)\]", f.read(), re.M))
        self.assertEqual(envs, set(core.BOARD_BY_ENV) | set(core.NOT_IN_UTILITY))

    def test_left_out_boards_are_not_in_the_list(self):
        self.assertFalse(set(core.NOT_IN_UTILITY) & set(core.BOARD_BY_ENV))

    @unittest.skipUnless(HAVE_FW, "FHTDMA_FIRMWARE_DIR not set")
    def test_gps_defaults_match_config_h(self):
        with open(os.path.join(FW_DIR, "include", "config.h"), encoding="utf-8") as f:
            text = f.read()
        macro = {"heltec_v3": "BOARD_HELTEC_V3", "heltec_v2": "BOARD_HELTEC_V2", "tbeam": "BOARD_TBEAM",
                 "xiao_s3_wio": "BOARD_XIAO_S3_WIO", "e22_400m_esp32": "BOARD_E22_ESP32",
                 "tbeam_supreme": "BOARD_TBEAM_SUPREME"}
        for env, m in macro.items():
            blk = text[text.index("defined(%s)" % m):]
            blk = blk[:blk.index("#elif", 10)] if "#elif" in blk[10:] else blk
            pins = [int(re.search(r"#define PIN_GPS_%s\s+(-?\d+)" % k, blk).group(1)) for k in ("RX", "TX", "PPS")]
            want = tuple(None if p < 0 else p for p in pins)
            self.assertEqual(core.BOARD_BY_ENV[env].gps, want, env)

    def test_433_boards_only_70cm(self):
        for b in core.BOARDS:
            if "433" in b.env or b.env.startswith("e22"):
                self.assertEqual(b.bands, ["70cm"])
            else:
                self.assertNotIn("70cm", b.bands)

    def test_port_candidates(self):
        self.assertEqual(core.Port("COM3", "", core.ESP_NATIVE).candidates()[0].env, "xiao_s3_wio")
        self.assertEqual(core.Port("COM4", "", core.CP210X).candidates()[0].env, "heltec_v3")
        self.assertEqual(core.Port("COM5", "", "1234:5678").candidates(), [])

    def test_chip_names(self):
        self.assertEqual(core.chip_from_esptool_name("ESP32-S3 (QFN56) (revision v0.2)"), "esp32s3")
        self.assertEqual(core.chip_from_esptool_name("ESP32-D0WD-V3 (revision v3.1)"), "esp32")


class Calls(unittest.TestCase):
    def test_calls(self):
        self.assertTrue(core.valid_net_call("KD2ABC"))
        self.assertFalse(core.valid_net_call("W6 MRR"))
        self.assertFalse(core.valid_node_call("KD2ABC-123"))
        self.assertTrue(core.looks_like_call("KD2ABC-3"))
        self.assertTrue(core.looks_like_call("kd2abc"))
        self.assertFalse(core.looks_like_call("NODE1"))


SET_OUT = """  call      KD2ABC
  group     off (independent hopping from the net call)
  mycall    KD2ABC-3
  band      33cm
  netmode   managed
  power     10 dBm max, adaptive on (margin 15 dB)
  gps       rx 44, tx 43, pps -1  (-1 = not wired)
"""


class Parsers(unittest.TestCase):
    def test_settings(self):
        s = core.parse_settings(SET_OUT)
        self.assertEqual(s["call"], "KD2ABC")
        self.assertEqual(s["mycall"], "KD2ABC-3")
        self.assertEqual(s["band"], "33cm")
        self.assertEqual(s["power"], 10)
        self.assertEqual(s["gps"], (44, 43, None))

    def test_status(self):
        self.assertEqual(core.parse_status("Firmware:  0.33.1\r\nNet call: KD2ABC")["firmware"], "0.33.1")

    def test_pinscan(self):
        new, _ = core.parse_pinscan("GPS data is arriving on GPIO1, the gps rx pin now: the GPS TX wire is right.",
                                    (1, None, 7))
        self.assertIsNone(new)
        new, why = core.parse_pinscan("Serial data is on GPIO7, the PPS pin: the GPS TX and PPS wires look swapped.\n"
                                      "Swap the two wires, or keep them and use: set gps 7 none 1\n", (1, None, 7))
        self.assertEqual(new, (7, None, 1))
        self.assertIn("swapped", why)
        new, _ = core.parse_pinscan("GPS TX looks like GPIO47 (serial data makes hundreds of edges). "
                                    "Use: set gps 47 none 7\n", (1, None, 7))
        self.assertEqual(new, (47, None, 7))
        new, why = core.parse_pinscan("No busy pin found. A GPS sends data", (1, None, 7))
        self.assertIsNone(new)
        self.assertIn("without GPS", why)

    def test_line_writer(self):
        got = []
        w = core._LineWriter(got.append)
        w.write("Writing at 0x00010000... (3 %)\rWriting at 0x00014000... (6 %)\r")
        w.write("Hash of data verified.\n")
        self.assertEqual(len(got), 3)
        self.assertEqual(core._PROGRESS_RE.search(got[1]).group(1), "6")


class FirmwareCheck(unittest.TestCase):
    def test_verify(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "heltec_v3"))
            data = b"\xe9" + os.urandom(100)
            with open(os.path.join(d, "heltec_v3", "firmware.bin"), "wb") as f:
                f.write(data)
            man = {"version": "9.9.9", "boards": {"heltec_v3": {"chip": "esp32s3", "images": [
                {"offset": "0x10000", "file": "heltec_v3/firmware.bin", "sha256": hashlib.sha256(data).hexdigest()}]}}}
            with open(os.path.join(d, "manifest.json"), "w") as f:
                json.dump(man, f)
            fw = core.Firmware.load(d)
            self.assertEqual(fw.version, "9.9.9")
            self.assertEqual(fw.images("heltec_v3")[0][0], 0x10000)
            with open(os.path.join(d, "heltec_v3", "firmware.bin"), "ab") as f:
                f.write(b"x")
            with self.assertRaises(core.FirmwareError):
                fw.images("heltec_v3")
            with self.assertRaises(core.FirmwareError):
                fw.images("tbeam")

    def test_bundled_manifest_if_built(self):
        fw = core.Firmware.load()
        for env in fw.manifest.get("boards", {}):
            ims = fw.images(env)
            self.assertTrue(any(off == 0x10000 for off, _ in ims), env)


class RegistryTest(unittest.TestCase):
    def test_conflict_and_suggest(self):
        with tempfile.TemporaryDirectory() as d:
            r = core.Registry(os.path.join(d, "n.json"))
            self.assertEqual(r.suggest("KD2ABC"), "KD2ABC-1")
            r.remember("KD2ABC-1", "aa:bb", "KD2ABC", "heltec_v3")
            self.assertEqual(r.suggest("KD2ABC"), "KD2ABC-2")
            self.assertEqual(r.suggest("KD2ABC", "aa:bb"), "KD2ABC-1")
            self.assertIsNone(r.conflict("KD2ABC-1", "aa:bb"))
            self.assertIsNotNone(r.conflict("KD2ABC-1", "cc:dd"))
            r.remember("KD2ABC-5", "aa:bb", "KD2ABC", "heltec_v3")   # board renamed
            self.assertNotIn("KD2ABC-1", core.Registry(r.path).nodes)


class Usb(unittest.TestCase):
    def test_native_ids(self):
        for vp in ("303A:1001", "303A:0002", "303A:4001", "2886:0056"):
            p = core.Port("COM60", "", vp)
            self.assertTrue(p.candidates(), vp)
            self.assertEqual(p.candidates()[0].env, "xiao_s3_wio")
            self.assertEqual(p.chip_label(), "ESP32-S3 native USB")


@unittest.skipIf(os.name == "nt", "Linux and macOS port permissions")
class PortAccess(unittest.TestCase):
    def check(self, access, groups, members, primary=1000):
        from unittest import mock
        import grp
        import pwd
        with tempfile.NamedTemporaryFile() as f:
            gid = 20
            st = os.stat_result((0o20660, 0, 0, 1, 0, gid, 0, 0, 0, 0))
            g = grp.struct_group(("dialout", "x", gid, members))
            me = pwd.getpwuid(os.getuid())
            pw = pwd.struct_passwd((me.pw_name, "x", os.getuid(), primary, "", "/", "/bin/sh"))
            with mock.patch("os.access", return_value=access), \
                    mock.patch("os.stat", return_value=st), \
                    mock.patch("os.getgroups", return_value=groups(gid)), \
                    mock.patch("grp.getgrgid", return_value=g), \
                    mock.patch("pwd.getpwuid", return_value=pw), \
                    mock.patch("pwd.getpwnam", return_value=pw):
                return core.port_access_problem(f.name), me.pw_name

    def test_can_open(self):
        self.assertEqual(self.check(True, lambda g: [], [])[0], "")

    def test_not_in_group(self):
        msg, _ = self.check(False, lambda g: [], [])
        self.assertIn("sudo usermod -aG dialout $USER", msg)
        self.assertIn("log out", msg)

    def test_added_but_not_logged_in_again(self):
        import pwd
        msg, _ = self.check(False, lambda g: [], [pwd.getpwuid(os.getuid()).pw_name])
        self.assertIn("log out and back in", msg)
        self.assertNotIn("usermod", msg)

    def test_missing_port_is_not_a_permission_problem(self):
        self.assertEqual(core.port_access_problem("/dev/nonexistent-port"), "")


class EsptoolChild(unittest.TestCase):
    def test_version_runs_in_child(self):
        lines = []
        core.run_esptool(["version"], lines.append)
        self.assertTrue(any("4.8.1" in l for l in lines), lines)

    def test_bad_port_reports(self):
        with self.assertRaises(RuntimeError) as cm:
            core.run_esptool(["--port", "/dev/nonexistent-port", "read_mac"], lambda l: None)
        self.assertIn("nonexistent", str(cm.exception))

    @unittest.skipUnless(sys.platform.startswith("linux"), "pseudo-terminal needs Linux")
    def test_stop_ends_it(self):
        import threading
        import time
        from sim_node import SimNode
        sim = SimNode()   # answers nothing esptool understands: esptool keeps trying to connect
        core.CANCEL.clear()
        threading.Timer(2.0, core.CANCEL.set).start()
        t0 = time.time()
        with self.assertRaises(core.Cancelled):
            core.run_esptool(["--port", sim.path, "--connect-attempts", "0", "read_mac"], lambda l: None)
        self.assertLess(time.time() - t0, 6)
        core.CANCEL.clear()


@unittest.skipUnless(sys.platform.startswith("linux"), "pseudo-terminal sim needs Linux")
class NodeTalk(unittest.TestCase):
    def test_read_and_change(self):
        from sim_node import SimNode
        sim = SimNode(gps_on=1)
        with core.Node(sim.path, log=lambda s: None) as n:
            info = n.read_info()
            self.assertEqual(info["firmware"], "0.33.1")
            self.assertEqual(info["call"], "NOCALL")
            self.assertEqual(info["gps"], (1, None, 7))
            n.checked("set call KD2ABC")
            n.checked("set band 33cm")
            with self.assertRaises(RuntimeError):
                n.checked("set call WAYTOOLONGCALL")
            out = n.command("pinscan", quiet=1.0, max_s=6, until="PPS shows")
            self.assertEqual(core.parse_pinscan(out, (1, None, 7))[0], None)
            info = n.read_info()
            self.assertEqual((info["call"], info["band"]), ("KD2ABC", "33cm"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
