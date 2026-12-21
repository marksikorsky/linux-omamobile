#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Validate retained Bluetooth over repeated rfkill cycles, without sleeping."""
import fcntl
import os
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cp2_core as c
import cp2_rtc as t
import automatic
sys.path.insert(0, str(Path(c.BASE)/"usage"))
import run as u

STAMP = Path("/run/komodo-bt-check/owner")
owner = os.environ.get("INVOCATION_ID")
hci = Path(t.HCI)
uart = Path(t.BT + t.SERIAL)


def powered():
    status = c.run("timeout", "4", "bluetoothctl", "show").splitlines()
    return {k.strip(): v.strip() for line in status if ":" in line
            for k,v in [line.split(":", 1)] if k.strip() in ("Powered", "Discovering")}


def guard():
    c.require(not c.glob.glob("/sys/class/bluetooth/hci*/hci*:*"), "Bluetooth in use")
    c.require(not c.stopping and not u.ARM.exists() and not Path(c.PARAM).exists()
              and (int(c.read(c.BATTERY+"capacity")) >= 8
                   and c.read(c.BATTERY+"status") == "Charging")
              and int(c.read(c.BATTERY+"temp")) < 395, "activity or charging changed")
    c.require(c.read(u.DRM) == "Off" and c.read("/sys/devices/platform/cpif/modem_state")
              == "ONLINE", "display or radio")
    automatic.storage()


def restore():
    if STAMP.is_file() and c.read(STAMP) == owner:
        c.run("rfkill", "unblock", "bluetooth")
        for _ in range(25):
            time.sleep(.2)
            if c.bluetooth() == "unblocked" and powered().get("Powered") == "yes":
                STAMP.unlink()
                return
        raise RuntimeError("Bluetooth power did not return")


def identity():
    return tuple((p.stat().st_ino, p.resolve()) for p in (uart, hci, hci/"power"))


def check():
    c.slot()
    automatic.platform()
    c.require(u.locked() and not STAMP.exists(), "busy")
    blank = c.BlankGuard()
    guard()
    initial = identity()
    phone = c.phone_idle()
    trial = t.Trial()
    for i in range(20):
        guard()
        blank.check()
        c.require(identity() == initial and c.bluetooth() == "unblocked" and
                  powered() == {"Powered":"yes", "Discovering":"no"}, "Bluetooth busy")
        c.require(c.phone_idle() == phone and u.locked(), "session changed")
        guard()
        blank.check()
        with STAMP.open("x") as f:
            f.write(owner)
        try:
            c.run("rfkill", "block", "bluetooth")
            time.sleep(.45)
            trial.bluetooth_off()
            c.require(identity() == initial, "controller changed")
        finally:
            restore()
        time.sleep(.65)
        guard()
        blank.check()
        c.require(identity() == initial, "controller changed")
        print("Bluetooth cycle", i+1, "registered yes powered yes", flush=True)
    c.require(c.phone_idle() == phone, "phone changed")
    print("All cycles passed. Controller unchanged.", flush=True)


if __name__ == "__main__":
    c.require(owner and os.geteuid() == 0, "system service required")
    os.chdir(c.BASE)
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, c.stop)
    if sys.argv[1:] == ["restore"]:
        restore()
    else:
        c.require(sys.argv[1:] == ["check"], "mode")
        locks = [open("/run/"+n+".lock", "a") for n in ("komodo-standby", "komodo-blank", "zuma-test")]
        for handle in locks:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check()
