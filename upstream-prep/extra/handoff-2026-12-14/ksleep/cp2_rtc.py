#!/usr/bin/python3
"""Single supervised RTC experiment on kernel #8. No automatic retry."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cp2_core as c

RTC = "/sys/class/rtc/rtc0/"
ALARM = RTC + "wakealarm"
WDT = "/sys/module/s3c2410_wdt/parameters/keep_in_suspend"
CONSOLE = "/sys/module/printk/parameters/console_suspend"
GAUGE = "/sys/bus/i2c/devices/4-0036/"
MODULE = "zuma_sleep-cp2-rtc.ko"
BT = "/sys/bus/serial/drivers/hci_uart_bcm/"
SERIAL = "serial0-0"
HCI = "/sys/class/bluetooth/hci0"


def qread():
    # One combined QH.QL read from MAX77779. No configuration writes.
    raw = c.run("i2ctransfer", "-y", "-f", "4", "w1@0x36", "0x4d", "r4")
    c.require(re.fullmatch(r"0x[\da-fA-F]{2}( 0x[\da-fA-F]{2}){3}", raw), "gauge read")
    a, b, d, e = (int(part, 16) for part in raw.split())
    return b << 24 | a << 16 | e << 8 | d


def epoch():
    return c.unsigned(c.read(RTC + "since_epoch"), 64)


def uptime():
    return float(c.read("/proc/uptime").split()[0])


def set_checked(path, value):
    c.write(path, value)
    c.require(c.read(path) == value, "cannot set " + path)


class Trial:
    # Keep this driver registered throughout the transaction. On the #8
    # image, tearing down serial0-0 during receive caused a kernel oops.
    retain_uart = True
    panel_module = "./km4_check-ffc.ko"
    files = {MODULE: "e5aa262b98dcd0445f8e27066a32059e18014df8ca75041035a3bf865057716d",
             panel_module: "e86b48b85d2aca1f0f0578f7f82b0cbfdb9780b55da0af7d52cca9141b7d6f8c",
             "check-display.sh": "e4f3c3b477a264345e46b039d37028f1aa56ba52ff125a4f571e2ffdbd4e6e68"}

    def __init__(self, seconds=18):
        c.require(seconds in (18, 45), "unsupported RTC interval")
        self.seconds = seconds
        owner = str(os.getpid())
        self.params = dict(c.PARAMS, rtc_owner=owner, deadman_s="180")
        self.args = ("./" + MODULE, "rtc_owner=" + owner, "deadman_s=180")

    def preflight(self):
        c.require(os.path.islink(BT + SERIAL) and os.path.isdir(HCI) and
                  "brcm,bcm4390-bt" in c.read(BT + SERIAL + "/of_node/compatible").split("\0"),
                  "Bluetooth model")
        c.require('androidboot.slot_suffix = "_b"' in c.read("/proc/bootconfig").splitlines(),
                  "not slot B")
        c.require(c.read(GAUGE + "name") == "max77779-fg" and
                  Path(GAUGE + "of_node/shunt-resistor-micro-ohms").read_bytes() ==
                  (2000).to_bytes(4, "big"), "wrong gauge")
        c.require(c.read(RTC + "name") == "s5m-rtc s2mpg14-rtc" and
                  abs(time.time() - epoch()) <= 3 and not c.read(ALARM), "RTC unavailable")
        c.require(c.read(WDT) == "N" and c.read(CONSOLE) == "Y", "unexpected power settings")
        qread()

    def bluetooth_off(self):
        c.require(c.bluetooth() == "blocked" and c.os.path.islink(BT + SERIAL)
                  and c.os.path.isdir(HCI) and not c.glob.glob("/sys/class/bluetooth/hci*/hci*:*"),
                  "Bluetooth changed")

    def disarm(self):
        # Never acknowledge or clear a newly installed external alarm.
        if c.read(ALARM) == str(self.target):
            c.write(ALARM, "0")
            c.require(c.read(ALARM) != str(self.target), "cannot clear alarm")

    def arm(self, cleanup):
        for path, old, new in ((WDT, "N", "Y"), (CONSOLE, "Y", "N")):
            c.require(c.read(path) == old, "power settings changed")
            cleanup.callback(set_checked, path, old)
            set_checked(path, new)
        c.run("sync")
        c.require(not c.read(ALARM), "RTC busy")
        self.target = epoch() + self.seconds
        c.write(ALARM, str(self.target))
        cleanup.callback(self.disarm)
        self.check()

    def check(self):
        self.bluetooth_off()
        c.require(c.read(ALARM) == str(self.target) and
                  self.seconds - 6 <= self.target - epoch() <= self.seconds,
                  "RTC alarm changed or too close")
        c.require(c.read(WDT) == "Y" and c.read(CONSOLE) == "N" and
                  c.read(c.BATTERY + "status") == "Discharging", "power changed")

    def start(self):
        self.rtc0 = epoch()
        self.q0 = qread()
        self.t0 = uptime()

    def finish(self):
        try:
            q1 = qread()
            dt = uptime() - self.t0
            diff = ((self.q0 - q1 + 2**31) % 2**32) - 2**31
            c.require(dt > 0 and diff > 0, "invalid measurement")
            print(f"CP2 sample RTC={epoch()-self.rtc0}s interval={dt:.2f}s ticks={diff} "
                  f"mean_mA={diff*2.5*3600/65536/dt:.2f}", flush=True)
        finally:
            # Save the raw transition even if CPIF is already down or mem failed.
            for line in c.read(c.DEBUG + "status").splitlines():
                if line.startswith(("suspends ", "last:", "cycle:", "now:", "restored interfaces:",
                                    "cp2:", "cp2-core:")):
                    print("CP2 trace", line, flush=True)

    def verify(self, started):
        c.require(c.read(WDT) == "N" and c.read(CONSOLE) == "Y" and
                  c.read(ALARM) != str(self.target), "incomplete cleanup")
        messages = c.suspend_messages(started)
        c.require(messages == "PM: suspend entry (deep)\nPM: suspend exit", "unconfirmed deep cycle")

    def verify_frames(self):
        # TE can still progress while blanked even if the first real frame fails.
        result = c.run("bash", "./check-display.sh")
        frames = re.search(r"frames/s=(\d+) frame_done/s=(\d+) TE/s=(\d+) missed=0 "
                           r"frames while blanked=0$", result)
        c.require(frames and min(map(int, frames.groups())) >= 50, "missing frames after sleep")
        print("CP2 display", frames[0], flush=True)


if __name__ == "__main__":
    try:
        c.main(Trial(45 if sys.argv[1:] == ["--supervised-rtc45"] else 18))
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        where = " ".join(f"{f.name}@{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)
                         if Path(f.filename).name in ("cp2_core.py", "cp2_rtc.py"))
        cause = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        if isinstance(exc, OSError):
            cause += f" errno={exc.errno}"
        sys.exit(f"CP2 failed: {cause} {where}")
