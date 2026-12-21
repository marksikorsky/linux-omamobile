#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Komodo #8. Each transaction has exactly one possible write of 'mem'."""
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cp2_core as c
import cp2_rtc as t
import automatic
os.chdir(c.BASE)
sys.path.insert(0, str(Path(c.BASE) / "usage"))
import run as u

DATA = "omamobile-sit-data.service"
OWNER = Path("/run/komodo-panel-idle/owner")
STATE = Path("/run/komodo-standby")
STAMP = STATE / "data"
PULSE = STATE / "pulse"
ID = os.environ.get("INVOCATION_ID")
need = c.require
read = c.read
run = c.run


def wait_until(predicate, seconds, reason):
    deadline = time.monotonic() + seconds
    while not predicate():
        need(time.monotonic() < deadline, reason)
        time.sleep(.2)


def data_state():
    return run("systemctl", "show", "--value", "-p", "ActiveState", DATA)


def mobile():
    return (data_state() == "active" and
            bool(run("ip", "-4", "route", "show", "default", "dev", "rmnet0")))


def mine(path):
    return path.is_file() and read(path).split()[0] == ID


def restore_panel():
    if mine(PULSE):
        if OWNER.is_file() and read(OWNER) == read(PULSE).split()[1]:
            t.set_checked(str(u.PANEL), "1")
        PULSE.unlink()


def restore_data():
    if mine(STAMP):
        if data_state() != "active":
            run("systemctl", "start", DATA)
        wait_until(mobile, 25, "mobile route unavailable")
        STAMP.unlink()
        print("Mobile route restored", flush=True)


def restore():
    try:
        restore_panel()
    finally:
        restore_data()


def quiescent(blank):
    blank.check()
    try:
        c.modem()
    except RuntimeError as exc:
        if str(exc) != "PCIe not idle":
            raise
        return False
    return True


def precheck():
    c.slot()
    check_kernel()
    automatic.check_links()
    c.use_managed_display()
    u.alarm_free()
    need(c.power_ready() and OWNER.is_file() and not u.ARM.exists(), "power or policy")
    blank = c.BlankGuard()
    need(u.locked() and not c.stopping, "session active")
    c.phone_idle()
    wait_until(lambda: quiescent(blank), 8, "modem busy before test")
    c.cameras_idle()
    need(not c.glob.glob("/sys/class/bluetooth/hci*/hci*:*"), "Bluetooth in use")
    pcm = c.glob.glob("/proc/asound/card0/pcm*/sub*/status")
    need(pcm and all(read(f) == "closed" for f in pcm), "audio in use")
    need(u.wireless() == "on" and run("ip", "-4", "route", "show", "default",
         "dev", "wlp1s0"), "Wi-Fi unavailable")
    need(data_state() == "inactive" or mobile(), "mobile transition")
    blank.check()
    return blank


def check_kernel():
    # TAINT_DIE persists for the boot even if the system looks responsive.
    need(not int(read("/proc/sys/kernel/tainted")) & (1 << 7), "kernel oops")
    need(Path("/sys/class/bluetooth/hci0").is_dir() and
         Path(t.BT + t.SERIAL).is_symlink(), "no Bluetooth device")


def probe_frames():
    """Screen pulse for attended commissioning only. Hand control back on touch."""
    need(u.locked() and read(u.DRM) == "Off" and read(u.PANEL) == "1", "panel in use")
    marks, initial = u.mark(), u.stats()
    need(OWNER.is_file() and not c.stopping, "panel owner")
    PULSE.write_text(ID + " " + read(OWNER))
    try:
        u.rate(u.STOCK)
        t.set_checked(str(u.PANEL), "0")
        need(marks == u.mark() and read(u.DRM) == "Off", "input")
        u.dpms("enable")
        time.sleep(.6)
        need(read(u.DRM) == "On" and u.stats()["refresh_hz"] == 60, "not displaying")
        a = u.stats()
        time.sleep(1)
        b = u.stats()
        counts = [(b[k] - a[k]) % (1 << bits) for k, bits in
                  (("frame_count", 32), ("frame_done", 32), ("hw_te_cnt", 16))]
        need(min(counts) >= 50 and all(initial[k] == b[k] for k in
             ("flips_late", "flip_timeouts")), "bad frames after wake")
    finally:
        restore_panel()
        if marks == u.mark() and read(u.DRM) == "On" and u.locked():
            c.phone_idle()
            if marks == u.mark():
                u.dpms("disable")
                time.sleep(.65)
        if read(u.DRM) == "Off" and marks == u.mark():
            u.rate(u.LOW)
    need(marks == u.mark() and not c.stopping, "input after wake")
    guard = c.BlankGuard()
    time.sleep(.25)
    guard.check()
    print("Verified frame_count, frame_done, TE", *counts, "blank=ok", flush=True)


class Probe(t.Trial):
    def verify_frames(self):
        probe_frames()


def cycle(rtc, blank=None):
    if blank is None:
        blank = precheck()
    need(not STAMP.exists() and not PULSE.exists(), "pending recovery")
    try:
        if data_state() == "active":
            blank.check()
            STAMP.write_text(ID)
            run("systemctl", "stop", DATA)
            title = "mobile data still active"
            wait_until(lambda: data_state() == "inactive" and all(
                not (int(read(p), 0) & 1) for p in c.glob.glob("/sys/class/net/rmnet*/flags")), 5, title)
        blank.check()
        c.idle(blank)
        wait_until(lambda: quiescent(blank), 8, "modem busy after data stop")
        sys.argv = [__file__, "--supervised-core" if rtc is None else
                    ("--supervised-rtc45" if rtc.seconds == 45 else "--supervised-rtc")]
        c.main(rtc)
        if rtc is None:
            probe_frames()
    finally:
        restore()
    need(u.wireless() == "on", "Wi-Fi power save")
    need("dev wlp1s0" in run("ip", "-4", "route", "get", "1.1.1.1"), "wrong default")
    c.selection(c.PM, "none")
    c.selection(c.MODE, "s2idle")
    u.alarm_free()
    check_kernel()
    automatic.storage()
    need(not c.stopping, "stopping")
    print("Restored Wi-Fi, default route and power settings", flush=True)


def main(command):
    need(os.geteuid() == 0 and ID and STATE.is_dir() and STATE.stat().st_uid == 0,
         "systemd service required")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, c.stop)
    with open("/run/komodo-standby.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if command == "restore":
            restore()
            return
        # Discover the actual TouchComm IRQ once for this worker. BlankGuard
        # checks that its identity remains stable at the transition boundaries.
        u.TOUCH = c.touch_paths()[1]
        if command in ("pilot", "watch", "batch"):
            if command == "batch":
                automatic.attempt(sys.modules[__name__], precheck())
            else:
                automatic.watch(sys.modules[__name__], command == "pilot")
            return
        count = {"core": 1, "one": 1, "long": 1, "series": 20, "repeat": 15,
                 "five": 5, "three": 3, "two": 2}[command]
        for i in range(count):
            print("Start", command, i + 1, flush=True)
            cycle(None if command == "core" else Probe(45 if command == "long" else 18))
            print("Passed", command, i + 1, flush=True)
            if i + 1 != count:
                time.sleep(3)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        where = " ".join(f"{f.name}@{f.lineno}" for f in traceback.extract_tb(exc.__traceback__))
        cause = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        if isinstance(exc, OSError):
            cause += f" errno={exc.errno}"
        sys.exit(f"Stopped: {cause} {where}")
