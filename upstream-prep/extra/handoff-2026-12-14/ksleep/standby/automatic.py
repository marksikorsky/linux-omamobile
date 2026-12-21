#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Komodo #8 only. The display stays off on a maintenance wake."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import time

import cp2_core as c
import cp2_rtc as t
import policy

UFS = Path("/sys/bus/platform/devices/13200000.ufs/power_info")
PENDING = Path("/var/lib/komodo-standby/pending")
NOTES = "c7dfbfac1579d28aa9d580f31efc0b64ab064e2869c5836ca93585e784533b2b"
NET = Path("/sys/class/net")
need, read, run = c.require, c.read, c.run


def platform():
    need(os.uname().release == c.KERNEL and
         hashlib.sha256(Path("/sys/kernel/notes").read_bytes()).hexdigest() == NOTES,
         "unknown kernel")
    need(run("systemctl", "show", "-p", "RuntimeWatchdogUSec", "--value") == "20s",
         "watchdog config changed")
    need(not PENDING.exists(), "previous sleep incomplete")
    storage()


def storage():
    need(not int(read("/proc/sys/kernel/tainted")) & (1 << 7), "kernel oops")
    expected = dict(gear="HS_GEAR4", lane="2", mode="FAST_MODE", rate="HS_RATE_B")
    need(all(read(UFS / k) == v for k, v in expected.items()), "UFS mode")


def check_links():
    # The charger can go offline while DWC3 still reports a host. Detect
    # this before stopping data or arming the persistent failure marker.
    need(c.one("/sys/class/udc/*/state") == "not attached", "USB still attached")
    storage()


def remote():
    return bool(run("ss", "-Hnt", "state", "established", "( sport = :22 )"))


def irq_id(name):
    # Allocation may change on a different boot or probe order.
    ids = []
    for entry in Path("/sys/kernel/irq").glob("[0-9]*/actions"):
        try:
            actions = read(entry).split(",")
        except FileNotFoundError:
            continue
        if name in actions:
            need(actions == [name], "shared wake IRQ")
            ids.append(entry.parent.name)
    need(len(ids) == 1 and ids[0].isdigit(), "ambiguous wake IRQ")
    return ids[0]


def power_count(irq):
    path = f"/sys/kernel/irq/{irq}/"
    need(read(path + "actions") == "Power", "power key mapping")
    counts = read(path + "per_cpu_count").split(",")
    need(len(counts) == 8, "IRQ count")
    return tuple(c.unsigned(v, 32) for v in counts)


def user_command(u, *args):
    user = u.as_user.copy()
    def invoke(*cmd):
        return subprocess.check_output(cmd, text=True, timeout=5, stderr=subprocess.DEVNULL,
                                       **user).strip()
    env = invoke("systemctl", "--user", "show-environment")
    instance, = [s.split("=", 1)[1] for s in env.splitlines()
                 if s.startswith("HYPRLAND_INSTANCE_SIGNATURE=")]
    user["env"] = dict(u.env, HYPRLAND_INSTANCE_SIGNATURE=instance)
    return invoke(*args)


def protected_lock(u):
    return (not Path(u.env["HOME"], ".local/state/omarchy/indicators/stay-awake").exists()
            and '"secure":true' in user_command(u, "omarchy-shell", "lock", "status")
            and not any(s.endswith("RUNNING") for s in
                        user_command(u, "pactl", "list", "short", "sinks").splitlines()))


def traffic():
    # Include all present data bearers. Device removal resets the grace period.
    return tuple(int(read(path / "statistics" / f"{way}_bytes"))
                 for path in sorted(NET.iterdir()) if path.name.startswith(("wl", "rmnet"))
                 for way in ("tx", "rx"))


def sync_state():
    fd = os.open(PENDING.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def arm():
    with PENDING.open("x") as f:
        f.write("Unverified standby transaction\n")
        f.flush()
        os.fsync(f.fileno())
    sync_state()


def disarm():
    PENDING.unlink()
    sync_state()


class Standby(t.Trial):
    def __init__(self, u, seconds=45, intervals=4):
        super().__init__(seconds)
        need(1 <= intervals <= 4, "intervals")
        self.limit = intervals
        self.u = u
        self.marks = u.mark()
        self.key_irq = irq_id("Power")
        self.timer_irqs = (irq_id("rtc-alarm0"), irq_id("s2mpg14-pmic"))
        self.power = power_count(self.key_irq)
        self.initial = u.stats()
        self.again = False
        self.samples = 0

    def finish(self):
        self.dt = t.uptime() - self.t0
        try:
            irq = read("/sys/power/pm_wakeup_irq")
        except OSError:
            irq = ""
        self.key = irq == self.key_irq or power_count(self.key_irq) != self.power
        super().finish()
        status = read(c.DEBUG + "status")
        self.timer = bool(not self.key and irq in self.timer_irqs and re.search(
            r"^last: wake-up status 0x0 0x40000, EINT masks ", status, re.M))

    def idle(self):
        return (not c.stopping and self.power == power_count(self.key_irq) and self.marks == self.u.mark() and
                read(self.u.DRM) == "Off" and c.power_ready() and
                not read(t.ALARM) and self.u.locked() and protected_lock(self.u))

    def checkpoint(self, position, blank):
        # A press consumed by the wake IRQ may never reach the compositor.
        # Use the same locked wake command as the distribution's sleep daemon.
        if self.key and read(self.u.DRM) == "Off" and self.u.locked():
            user_command(self.u, "omamobile-keys", "wake")
            print("Power wake requested", flush=True)
        storage()
        self.samples += 1
        self.again = policy.allow_next(0, self.seconds, self.dt, self.timer, self.idle())
        if self.again:
            blank.check(rediscover=True)
            c.use_managed_display()
            need(abs(time.time() - t.epoch()) <= 3, "RTC drift")
        print("Verified sleep", self.samples, "timer", self.timer, "idle", self.again, flush=True)
        return (self.again and position + 1 < self.limit and
                policy.allow_next(position, self.seconds, self.dt, self.timer, self.again))

    def returned(self):
        storage()
        self.again = self.again and self.idle()
        now = self.u.stats()
        need(now["flip_timeouts"] == self.initial["flip_timeouts"] and
             now["flips_late"] == self.initial["flips_late"] and
             read(self.u.PANEL) == "1" and not now["panel_asleep"], "display recovery")
        if read(self.u.DRM) == "On":
            need(now["frame_done"] != self.initial["frame_done"], "no frame on user wake")
        elif self.again:
            c.use_managed_display()
        print("Standby returned, display", read(self.u.DRM), "intervals", self.samples, flush=True)


def attempt(s, blank, seconds=45, intervals=1):
    """The persistent latch is consumed only after validating the entire return."""
    platform()
    trial = Standby(s.u, seconds, intervals)
    need(trial.idle(), "standby interrupted")
    blank.check()
    need(not remote(), "remote session")
    q0 = t.qread()
    t0 = t.uptime()
    arm()
    s.cycle(trial, blank)
    need(trial.samples > 0, "no sleep verified")
    duration = t.uptime() - t0
    ticks = ((q0 - t.qread() + 2**31) % 2**32) - 2**31
    print(f"With setup and network recovery {duration:.2f}s ticks={ticks} "
          f"mean_mA={ticks * 2.5 * 3600 / 65536 / duration:.2f}", flush=True)
    disarm()
    return trial.again and trial.idle()


def watch(s, pilot=False):
    u = s.u
    platform()
    idle = policy.Idle(delay=15 if pilot else policy.WAIT)
    print("Waiting for next screen on and off", flush=True)
    while not c.stopping:
        time.sleep(2)
        screen = read(u.DRM)
        eligible = (screen == "Off" and s.OWNER.is_file() and not u.ARM.exists()
                    and read(c.BATTERY + "status") == "Discharging"
                    and int(read(c.BATTERY + "capacity")) > 18 and not read(t.ALARM)
                    and not Path(c.PARAM).exists() and (NET / "wlp1s0").is_dir())
        try:
            values = traffic() if eligible else ()
        except FileNotFoundError:
            eligible, values = False, ()
        stamp = u.mark() if eligible else ()
        was_on = idle.observed_on
        if not idle.observe(time.monotonic(), screen, eligible, values, stamp):
            if idle.observed_on and not was_on:
                print("Observed display on", flush=True)
            continue
        try:
            if remote() or not protected_lock(u):
                idle.postponed(time.monotonic())
                continue
            blank = s.precheck()
            if u.mark() != stamp or remote():
                idle.postponed(time.monotonic())
                continue
        except (RuntimeError, OSError) as exc:
            if pilot:
                raise
            print("Deferred before changes", str(exc) if isinstance(exc, RuntimeError)
                  else type(exc).__name__, flush=True)
            idle.postponed(time.monotonic())
            continue
        print("Locked screen idle, entering standby", flush=True)
        # Restore the data routes and allow online time after every sleep.
        # Chained intervals remain available only to the offline harness.
        again = attempt(s, blank, 18 if pilot else 45)
        if pilot:
            print("Pilot complete", flush=True)
            return
        idle.resumed(time.monotonic(), again)
        if again:
            idle.baseline = (u.mark(), traffic())
