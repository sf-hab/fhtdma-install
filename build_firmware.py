"""Build every board's firmware with PlatformIO and collect it for the setup utility.

    git clone https://github.com/sf-hab/fh-tdma-lora
    python build_firmware.py [--source fh-tdma-lora] [env ...]

Builds each board in fhcore.BOARDS from the firmware source (default ./fh-tdma-lora).

Writes firmware/<env>/*.bin and firmware/manifest.json with each image's
flash offset and SHA-256. The offsets come from PlatformIO's own project metadata,
so they match what `pio run -t upload` writes.

With the environment variable FH_UPDATE_KEY set (the update signing key, PEM), also
writes updates/FH-TDMA-<version>-<env>.fhu: each board's signed update file for
Bluetooth updates from the phone page (tools/fhupdate.py in the firmware source).
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "firmware")
UPD = os.path.join(HERE, "updates")      # signed Bluetooth update files, not bundled in the utility
ROOT = os.path.join(HERE, "fh-tdma-lora")   # firmware source; --source changes it

sys.path.insert(0, HERE)
import fhcore  # noqa: E402


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def fw_version():
    with open(os.path.join(ROOT, "include", "config.h"), encoding="utf-8") as f:
        m = re.search(r'#define\s+FW_VERSION\s+"([^"]+)"', f.read())
    return m.group(1) if m else "unknown"


def git_commit():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return ""


def main(envs):
    pio = os.environ.get("PIO", "pio")
    envs = envs or [b.env for b in fhcore.BOARDS]
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    manifest = {"version": fw_version(), "commit": git_commit(), "boards": {}}
    signer = os.path.join(ROOT, "tools", "fhupdate.py")
    sign = bool(os.environ.get("FH_UPDATE_KEY", "").strip()) and os.path.isfile(signer)
    if os.path.isdir(UPD):
        shutil.rmtree(UPD)
    if sign:
        os.makedirs(UPD)
    elif os.path.isfile(signer):
        print("FH_UPDATE_KEY not set: no Bluetooth update files (.fhu)", flush=True)
    for env in envs:
        print("=== %s" % env, flush=True)
        subprocess.check_call([pio, "run", "-e", env], cwd=ROOT)
        meta = json.loads(subprocess.check_output(
            [pio, "project", "metadata", "-e", env, "--json-output"], cwd=ROOT, text=True))[env]
        extra = meta.get("extra", {})
        images = [(im["offset"], im["path"]) for im in extra.get("flash_images", [])]
        app = os.path.splitext(meta["prog_path"])[0] + ".bin"
        images.append((extra.get("application_offset", "0x10000"), app))
        d = os.path.join(OUT, env)
        os.makedirs(d)
        entry = {"chip": fhcore.BOARD_BY_ENV[env].chip, "images": []}
        for off, path in images:
            name = os.path.basename(path)
            shutil.copy(path, os.path.join(d, name))
            entry["images"].append({"offset": off, "file": "%s/%s" % (env, name),
                                    "sha256": sha256(path), "size": os.path.getsize(path)})
            print("  %-8s %s" % (off, name))
        manifest["boards"][env] = entry
        if sign:
            fhu = os.path.join(UPD, "FH-TDMA-%s-%s.fhu" % (manifest["version"], env))
            subprocess.check_call([sys.executable, signer, "make", "--key", "-", "--env", env,
                                   "--version", manifest["version"], app, fhu])
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    print("Firmware %s for %d boards in %s" % (manifest["version"], len(envs), OUT))


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] == "--source":
        ROOT = os.path.abspath(args[1])
        args = args[2:]
    main(args)
