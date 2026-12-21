#!/usr/bin/python3
"""Komodo #8 suspend transactions. The standalone core test aborts in syscore.

The separate RTC supervisor can enter firmware once per module load. Only
the managed standby path may request a new transaction after a verified wake.
"""
import errno
import fcntl
import glob
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
from contextlib import ExitStack
from time import sleep, time

BASE = "/var/lib/k1214"
DEBUG = "/sys/kernel/debug/zuma_sleep/"
PARAM = "/sys/module/zuma_sleep/parameters/"
DECON = "/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats"
SCREEN_OFF = "/sys/module/gs_decon/parameters/screen_off"
MANAGED_DISPLAY = False
KEY = "/sys/bus/platform/devices/gpio-keys/power/wakeup"
TOUCH = "/sys/bus/spi/drivers/synaptics-tcm/spi0.0"
WAKE = "/sys/power/wakeup_count"
BATTERY = "/sys/class/power_supply/max77779-battery/"
PM = "/sys/power/pm_test"
MODE = "/sys/power/mem_sleep"
STATE = "/sys/power/state"
CP = "/sys/kernel/debug/gs201-pcie-cp/status"
WIFI = "/sys/bus/platform/drivers/gs201-pcie/13120000.pcie"
MIX = "name='TDM_0_RX Mixer EP6'"
KERNEL = "7.3.0-rc6-omamobile-komodo+"
MODULES = {
    "zuma_sleep-cp2.ko": "391330165e89c4ae1dbf1122d3632653ef4d4f7688449597edeed12668a35e74",
    "komodo_amps.ko": "fb49cefdcba14f05496445b4c518a79c436de03ab8e2e6691a0fec72cfecf438",
    "km4_check.ko": "e6ecf44d1183c003d8e706920c196e77319bb30410ea4f696f1202e68e4480ab",
}
PARAMS = dict(cp_trial="Y", enable="Y", keep_display="Y", gates="Y", s2mpu="Y",
              pd_cycle=str(0x7ffcf), s2mpu_nr="13", sleep_hint="6", deadman_s="0",
              wakeup_int_en=str(0x180bf), wakeup2_int_en=str(0x1f0))
DOMAINS = set("g3d embedded_g3d dpub dpuf0 dpuf1 g2d gdc gse mcsc mfc rgbp "
              "tnr yuvp aoc aur bw eh ispfe tpu nocl0 nocl1a nocl1b nocl2aa "
              "nocl2ab hsi0 hsi1 hsi2".split())
PHONE_STATE = "/run/omamobile-sit/state.json"
stopping = False


def stop(signum, frame):
    # Defer termination until a safe point. Never interrupt the unwind.
    global stopping
    stopping = True


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def use_managed_display():
    """Opt into the verified boot-local KMS driver. Require normal blanking."""
    global DECON, SCREEN_OFF, MANAGED_DISPLAY
    root = Path("/sys/bus/platform/devices/19470000.display-controller")
    mode = "/sys/module/komodo_scan/parameters/screen_off"
    require((root / "driver").resolve().name == "gs-decon-lab" and
            read(root / "idle_scanout") == "1" and read(mode) == "1" and
            read("/sys/module/komodo_scan/parameters/max_refresh") == "60" and
            read("/sys/module/komodo_mif/parameters/errors") == "0" and
            read("/sys/module/komodo_mif/parameters/lease") == "0" and
            read("/sys/module/clk_acpm/parameters/mif_khz") == "421000", "display policy busy")
    DECON, SCREEN_OFF, MANAGED_DISPLAY = str(root / "stats"), mode, True


def power_ready():
    if read(BATTERY + "status") != "Discharging":
        return False
    capacity = int(read(BATTERY + "capacity"))
    if not MANAGED_DISPLAY:
        return capacity > 25
    return (capacity > 18 and int(read(BATTERY + "voltage_now")) >= 3500000 and
            50 <= int(read(BATTERY + "temp")) < 400 and
            read("/sys/class/power_supply/max77779-charger/online") == "0")


def read(path):
    return Path(path).read_text().strip()


def write(path, value):
    # Don't create missing sysfs files. One syscall, no retries of 'mem'.
    data = (value + "\n").encode()
    fd = os.open(path, os.O_WRONLY)
    try:
        require(os.write(fd, data) == len(data), "short write")
    finally:
        os.close(fd)


def run(*args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, timeout=15, env=dict(os.environ, LC_ALL="C"))
    require(proc.returncode == 0, args[0] + " failed")
    return proc.stdout.strip()


def one(pattern):
    files = glob.glob(pattern)
    require(len(files) == 1, "missing or ambiguous device")
    return read(files[0])


def selection(path, mode):
    require(re.findall(r"\[(\w+)\]", read(path)) == [mode], "unexpected " + path)


def unsigned(value, bits):
    require(re.fullmatch("[0-9]{1,20}", value), "invalid counter")
    count = int(value)
    require(count < (1 << bits), "counter overflow")
    return count


def field(name, stats=None):
    text = read(DECON) if stats is None else stats
    values = re.findall(rf"^{name} (.*)$", text, re.M)
    require(len(values) == 1, "display counters")
    if name == "hw_te_cnt" and re.fullmatch("0x[0-9a-f]{1,8}", values[0]):
        return int(values[0], 16)
    return unsigned(values[0], 64)


def touch_paths():
    # As in touch-guard.sh, the exclusive interrupt is named for the SPI
    # device. Neither the IRQ nor the input number is stable across boots.
    inputs = glob.glob(TOUCH + "/input/input[0-9]*")
    require(len(inputs) == 1 and re.search(r"/input[0-9]+$", inputs[0]), "touch input")
    irqs = []
    for path in glob.glob("/sys/kernel/irq/[0-9]*/actions"):
        actions = read(path).split(",")
        if "spi0.0" in actions:
            require(len(actions) == 1, "shared touch IRQ")
            irqs.append(path.removesuffix("actions"))
    require(len(irqs) == 1, "touch IRQ")
    return inputs[0], irqs[0]


class BlankGuard:
    """Keep one baseline for this already-blank display. Never read evdev."""

    def __init__(self):
        self.input, self.irq = touch_paths()
        self.initial = self.sample()

    def sample(self):
        require(one("/sys/class/drm/card*-*/dpms") == "Off" and
                read(SCREEN_OFF) == "1", "panel active")
        stats = read(DECON)
        require(field("trigger_masked", stats) == 1, "display unmasked")
        # A brief unblank can begin a frame without completing it. TE
        # pulses alone are normal even when scanout has stopped.
        frames = tuple(field(k, stats) for k in ("frame_start", "frame_done", "flip_timeouts"))
        require(read(KEY) == "enabled" and read(KEY + "_active") == "0", "keys unavailable or active")
        keys = unsigned(read(KEY + "_active_count"), 64)
        require(os.path.islink(TOUCH) and read(self.input + "/name") == "Synaptics TouchComm Touchscreen"
                and read(self.input + "/inhibited") == "0" and read(self.irq + "actions") == "spi0.0",
                "touch unavailable")
        counts = read(self.irq + "per_cpu_count").split(",")
        require(len(counts) == 8, "touch CPU count")
        return frames, keys, tuple(unsigned(v, 32) for v in counts)

    def check(self, *, rediscover=False):
        if rediscover:
            require(touch_paths() == (self.input, self.irq), "touch device changed")
        current = self.sample()
        if current != self.initial:
            changed = [name for i, name in enumerate(("frames", "keys", "touch IRQ"))
                       if current[i] != self.initial[i]]
            raise RuntimeError("input activity or display change " + ", ".join(changed))
        require(not stopping, "interrupted or input activity")


def slot():
    lines = run("komodo-bootctl", "check", "/dev/disk/by-partlabel/devinfo", "b")
    require("slot b successful: yes" in lines.splitlines(), "slot B")


def modem(*, after_rtc=False):
    require(read("/sys/module/pcie_gs201_cp/parameters/elbi_order") == "2" and
            read("/sys/module/cpif/parameters/keep_link_up") == "0", "PCIe parameters")
    # CP-initiated wake can still have a real transfer in flight when
    # /sys/power/state returns. Only wait AFTER a verified deep cycle.
    for step in range(21 if after_rtc else 1):
        require(read("/sys/devices/platform/cpif/modem_state") == "ONLINE", "CP offline")
        status = read(CP)
        require(re.search(r"^faults: 0x0, ctrl irq (?:off|on)(?:,|$)", status, re.M),
                "PCIe fault or unavailable")
        if (re.search(r"^state: cp -, phy 1/0, link 0, atu 0(?:,|$)", status, re.M) and
                re.search(r"^faults: 0x0, ctrl irq off(?:,|$)", status, re.M)):
            break
        require(after_rtc and step < 20 and not stopping, "PCIe not idle")
        sleep(.05)
    for service in ("komodo-modem", "komodo-modem-nosleep", "sitd"):
        run("systemctl", "is-active", "--quiet", "omamobile-" + service)
    identity = run("systemctl", "show", "-p", "MainPID", "-p", "NRestarts",
                   "omamobile-sitd.service")
    require(re.search(r"^MainPID=[1-9]\d*$", identity, re.M) and
            "NRestarts=0" in identity.splitlines(), "sitd restarted")
    return identity


def cameras_idle():
    # Include new receivers even before the driver creates debugfs entries.
    required = {"1c040000.csis", "1c050000.csis"}
    for base in ("/sys/bus/platform/devices/", "/sys/kernel/debug/"):
        required.update(Path(p).name for p in glob.glob(base + "1c*.csis"))
    regs = glob.glob("/sys/kernel/debug/1c*.csis/regs")
    require(required <= {Path(p).parent.name for p in regs}, "camera status unavailable")
    require(all(read(p) == "not streaming" for p in regs), "camera in use")


def idle(blank, *, rediscover=False):
    blank.check(rediscover=rediscover)
    require(power_ready(), "battery")
    require(one("/sys/class/udc/*/state") == "not attached" and
            one("/sys/bus/platform/devices/*ufs*/spm_lvl") == "5", "USB or UFS")
    require(not read("/sys/class/rtc/rtc0/wakealarm"), "RTC busy")
    cameras_idle()
    pcm = glob.glob("/proc/asound/card0/pcm*/sub*/status")
    require(pcm and all(read(f) == "closed" for f in pcm), "audio in use")
    require(not glob.glob("/sys/class/bluetooth/hci*/hci*:*"), "Bluetooth in use")
    require(run("systemctl", "show", "--value", "-p", "ActiveState",
                "omamobile-sit-data.service") == "inactive", "mobile data service")
    require(all((int(read(p), 0) & 1) == 0 for p in glob.glob("/sys/class/net/rmnet*/flags")),
            "mobile data in use")


def blocks(*, aoc_notified=False):
    lines = read(DEBUG + "blocks").splitlines()
    pairs = re.findall(r"^(\w+) (ON|off) ", "\n".join(lines), re.M)
    power = dict(pairs)
    require(len(lines) == len(DOMAINS) and power.keys() == DOMAINS, "incomplete domain list")
    # The 13-interface restore mask also requires HSI0 and HSI2 to be on.
    # AoC powers down its own domain after ap_sleep_notify entering. It is
    # outside pd_cycle. Check it again after the matching exit notification.
    off = sorted(k for k in DOMAINS if not k.startswith("nocl") and
                 not (k == "aoc" and aoc_notified) and power[k] != "ON")
    require(not off, "domain off " + ", ".join(off))
    return power


def status(after=False, *, rtc_before=None):
    text = read(DEBUG + "status")

    def row(prefix, pattern):
        rows = [line for line in text.splitlines() if line.startswith(prefix)]
        match = re.fullmatch(pattern, rows[0]) if len(rows) == 1 else None
        if not match and len(rows) == 1 and prefix == "cp2:":
            # The module is unloaded on failure. Retain just the numeric GPIO diagnostics.
            values = re.findall(r"\b(in|wake|ready|released|final|lost|errors) (0x[\da-f]{1,8}|0)\b",
                                rows[0])
            raise RuntimeError("CP2 GPIO " + " ".join(f"{k}={v}" for k, v in values))
        require(match, "unexpected " + prefix)
        return match.groups()

    n = int(after)
    slept = int(after and rtc_before is not None)
    row("suspends ", f"suspends {n}, the SoC slept {slept}, stayed up {n-slept}")
    row("cp2-core:", f"cp2-core: guard {n+slept} smc errors 0")
    now = row("now: SoC", r"now: SoC down count (\d+), memory down count (\d+), firmware buffer found")
    zero = r"(?:0x)?0"
    if after:
        counts = row("last: SoC", r"last: SoC down count (\d+) -> (\d+), memory down count (\d+) -> (\d+)")
        if slept:
            require(counts == (rtc_before[0], now[0], rtc_before[1], now[1]) and
                    int(now[0]) == int(rtc_before[0]) + 1 and int(now[1]) > int(rtc_before[1]),
                    "unconfirmed SoC or memory sleep")
        else:
            require(counts == (now[0], now[0], now[1], now[1]), "firmware sleep detected")
        row("cycle:", rf"cycle: down 0x7ffcf stuck {zero} up 0x7ffcf refused {zero} "
                      rf"waits 0 last {zero} plane restored 1")
        row("restored interfaces:", "restored interfaces: 0x1fff")
        lost = r"(?:0x[0-9a-f]|0)" if slept else zero
        top = row("cp2:", r"cp2: in 0xd wake 0x[df] ready 0x[df] released 0x[df] final 0x[df] "
                          rf"lost {lost} errors {zero} top (0x[0-9a-f]+|0) -> (0x[0-9a-f]+|0)")
        if slept:
            require(int(top[1], 0) == 0xfff3, "TOP_OUT not restored")
        else:
            require(top[0] == top[1], "TOP_OUT changed on early return")
    else:
        row("cp2:", rf"cp2: in {zero} wake {zero} ready {zero} released {zero} final {zero} "
                    rf"lost {zero} errors {zero} top {zero} -> {zero}")
    return now


def restore_modes():
    # Never remove the core guard while deep is selected. Report even a
    # transient failure, but try to put the original modes back once more.
    failed = False
    for path, mode in ((MODE, "s2idle"), (PM, "none")):
        try:
            write(path, mode)
            selection(path, mode)
        except (OSError, RuntimeError):
            failed = True
            write(path, mode)
            selection(path, mode)
    require(not failed, "mode restoration needed a retry")


def phone_idle():
    stamp = run("./phone_idle.py")
    require(re.fullmatch("[0-9a-f]{64}", stamp), "telephony unavailable")
    return stamp


def phone_generation():
    # sitd atomically replaces the public file on change. Reject any new
    # publication during the final probe and sysfs checks, even an idle one.
    info = os.stat(PHONE_STATE, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode), "telephony state unavailable")
    return info.st_dev, info.st_ino, info.st_ctime_ns


def core_once(identity, wlan, phone, blank, rtc=None):
    selection(PM, "none")
    selection(MODE, "s2idle")
    require(not os.path.exists(DEBUG + "pd_off"), "incompatible sleep module")
    before = status()
    power = blocks(aoc_notified=True)
    blank.check()
    test = "core" if rtc is None else "none"
    with ExitStack() as cleanup:
        cleanup.callback(restore_modes)
        if rtc is None:
            write(PM, "core")
        selection(PM, test)
        blank.check()
        write(MODE, "deep")
        idle(blank)
        require(read(wlan) == "disabled" and not os.path.exists(WIFI), "Wi-Fi powered")
        if rtc is None:
            require(bluetooth() == "blocked", "Bluetooth powered")
        else:
            rtc.bluetooth_off()
        require(modem() == identity and status() == before, "changed before test")
        params = PARAMS if rtc is None else rtc.params
        require(all(read(PARAM + k) == v for k, v in params.items()), "module parameters")
        if rtc is not None:
            rtc.arm(cleanup)
        # Block for at most two seconds if a wakeup source is active. The
        # kernel rejects the exact count below if another event intervened.
        wakes = run("timeout", "2", "cat", WAKE)
        unsigned(wakes, 32)
        generation = phone_generation()
        require(phone_idle() == phone, "telephony changed before core")
        blank.check(rediscover=True)
        selection(MODE, "deep")
        selection(PM, test)
        cameras_idle()
        require(phone_generation() == generation and not stopping, "interrupted or phone changed")
        # Keep failures here outside the special EBUSY handling for mem.
        if rtc is not None:
            rtc.start()
        write(WAKE, wakes)
        # A touch IRQ need not have registered as a system wakeup yet.
        blank.check()
        selection(MODE, "deep")
        selection(PM, test)
        if rtc is not None:
            rtc.check()
        started = int(time())
        require(phone_generation() == generation and not stopping, "interrupted or phone changed")
        try:
            write(STATE, "mem")
        except OSError as exc:
            if rtc is not None or exc.errno != errno.EBUSY:
                raise
        else:
            if rtc is None:
                raise RuntimeError("missing kernel wake request")
        finally:
            if rtc is not None:
                rtc.finish()
        selection(PM, test)
        selection(MODE, "deep")
    # EBUSY alone can mean an unrelated failure before syscore.
    if rtc is None:
        require(status(True) == before, "sleep counts changed")
    else:
        status(True, rtc_before=before)
    resumed = blocks(aoc_notified=True)
    # AoC can wake autonomously before the AP sends its exit notification.
    # Only accept off -> ON here. The pre-notification and final checks
    # still require AoC ON, and every other domain must match exactly.
    changed = [f"{k} {power[k]}->{resumed[k]}" for k in sorted(power)
               if power[k] != resumed[k] and (k, power[k], resumed[k]) != ("aoc", "off", "ON")]
    require(not changed, "domain mismatch " + ", ".join(changed))
    require(modem(after_rtc=rtc is not None) == identity, "modem changed")
    return started


# Only request matching lines. Never dump the kernel log on a failed wake.
PM_EVENTS = r"^PM: (suspend entry|suspend debug|suspend exit|System core suspend callback)"
STORAGE_ERRORS = (r"(?i:lane [0-9]+ calibration timed out|no calibration after the sleep|"
                  r"ufs phy calibration failed|(?:ufshcd|ufs-exynos|\.ufs).*(?:fatal|"
                  r"timed out|link startup failed|host reset failed|saved_err [1-9a-f]|"
                  r"saved_err 0x0*[1-9a-f])|I/O error, dev |buffer I/O error|"
                  r"EXT4-fs (?:error|warning)|aborting journal|remounting filesystem read-only)")


def suspend_messages(started):
    messages = run("journalctl", "-k", "-b", "-q", "--no-pager", "-o", "cat",
                   f"--since=@{started}", "--grep=" + PM_EVENTS + "|" + STORAGE_ERRORS)
    require(not re.search(STORAGE_ERRORS, messages), "storage error during resume")
    return messages


def verify_core_test(started):
    # A later syscore callback may have failed after our wake request. Only
    # suspend_test(TEST_CORE) emits this marker on the path through syscore.
    messages = suspend_messages(started)
    require(re.fullmatch(r"PM: suspend entry \(deep\)\n"
                         r"PM: suspend debug: Waiting for \d+ second\(s\)\.\n"
                         r"PM: suspend exit", messages), "unconfirmed core test")


def bluetooth():
    states = re.findall(r"^bluetooth\s+(blocked|unblocked)$",
                        run("rfkill", "-n", "-o", "TYPE,SOFT"), re.M)
    require(len(states) == 1, "Bluetooth state")
    return states[0]


def route():
    match = re.search(r": values=(on|off)$", run("amixer", "-c0", "cget", MIX), re.M)
    require(match, "EP6 route")
    return match[1]


def panel(op, module="./km4_check.ko"):
    run("insmod", module, "op=" + str(op))
    run("rmmod", "km4_check")
    if op == 3:
        te = field("hw_te_cnt")
        sleep(.25)
        require(field("hw_te_cnt") != te, "panel not updating")


def wifi_ready(wlan):
    if read(wlan) != "enabled" or not os.path.exists(WIFI):
        return False
    routes = run("ip", "-4", "route", "show", "default")
    match = re.search(r"^default via ([0-9.]+) dev (wl\w+)", routes, re.M)
    if not match:
        return False
    try:
        run("ping", "-q", "-I", match[2], "-c1", "-W1", match[1])
    except RuntimeError:
        return False
    return True


def verify_wifi(wlan):
    for _ in range(60):
        if wifi_ready(wlan):
            return
        sleep(1)
    raise RuntimeError("Wi-Fi did not return")


def check_module(params=PARAMS):
    require(not os.path.exists(DEBUG + "pd_off"), "incompatible sleep module")
    require(all(read(PARAM + k) == v for k, v in params.items()), "module parameters")
    status()
    blocks()


def load_guard(undo, rtc):
    args = ("./zuma_sleep-cp2.ko",) if rtc is None else rtc.args
    run("insmod", *args, "cp_trial=1", "keep_display=1",
        "pd_cycle=0x7ffcf", "s2mpu_nr=13", "sleep_hint=6", "wakeup_int_en=0x180bf")
    undo.callback(run, "rmmod", "zuma_sleep")
    check_module(PARAMS if rtc is None else rtc.params)


def display_cycle(identity, wlan, phone, blank, rtc):
    with ExitStack() as undo:
        blank.check()
        undo.callback(panel, 3, "./km4_check.ko" if rtc is None else rtc.panel_module)
        panel(2)
        blank.check()
        undo.callback(blocks)
        undo.callback(run, "./aocsh.py", "ap_sleep_notify", "exiting")
        run("./aocsh.py", "ap_sleep_notify", "entering")
        return core_once(identity, wlan, phone, blank, rtc)


def supervised(rtc=None):
    slot()
    require(os.access(WAKE, os.R_OK | os.W_OK), "wakeup counter unavailable")
    blank = BlankGuard()
    idle(blank)
    identity = modem()
    phone = phone_idle()
    selection(MODE, "s2idle")
    selection(PM, "none")
    require(not os.path.exists("sleep-bringup") and not os.path.exists("/run/zuma-prep-started"),
            "other test boot")
    for name in ("zuma_sleep", "komodo_amps", "km4_check", "komodo_meter", "komodo_rails"):
        require(not os.path.exists("/sys/module/" + name), "other lab module loaded")
    require(read("/sys/module/gs_dsim_cmd/parameters/allow_tx") == "Y", "DSIM")
    regs = [str(Path(f).with_name("state")) for f in glob.glob("/sys/class/regulator/*/name")
            if read(f) == "wlan-reg-on"]
    require(len(regs) == 1 and wifi_ready(regs[0]), "Wi-Fi unavailable")
    wlan = regs[0]
    timeouts, bt, mixer = field("flip_timeouts"), bluetooth(), route()
    blank.check()
    with ExitStack() as undo:
        undo.callback(verify_wifi, wlan)
        if not os.path.exists("/sys/module/drm_display_helper"):
            run("modprobe", "drm_display_helper")
            if os.path.exists("/sys/module/drm_display_helper"):
                undo.callback(run, "rmmod", "drm_display_helper")
            blank.check()
        run("insmod", "./komodo_amps.ko")
        undo.callback(run, "rmmod", "komodo_amps")
        blank.check()
        guard = undo.enter_context(ExitStack())
        load_guard(guard, rtc)
        require(phone_idle() == phone and not stopping, "interrupted before Bluetooth")
        blank.check()
        if bt == "unblocked":
            undo.callback(run, "rfkill", "unblock", "bluetooth")
            run("rfkill", "block", "bluetooth")
            blank.check()
        if rtc is not None:
            rtc.bluetooth_off()
            blank.check()
        if mixer == "on":
            undo.callback(run, "amixer", "-q", "-c0", "cset", MIX, "on")
            run("amixer", "-q", "-c0", "cset", MIX, "off")
        sleep(.25)
        require(route() == "off" and "DSP is IDLE" in run("./aocsh.py", "audio", "dsp_state"),
                "DSP busy")
        # Scan IRQ names before querying sitd. Only read the pinned counters
        # in the short window between its reply and the Wi-Fi operation.
        idle(blank, rediscover=True)
        require(phone_idle() == phone and not stopping, "interrupted before Wi-Fi")
        blank.check()
        undo.callback(run, "./wifi.sh", "on")
        run("./wifi.sh", "off")
        require(not stopping and read(wlan) == "disabled", "Wi-Fi off interrupted")
        started = display_cycle(identity, wlan, phone, blank, rtc)
        managed = MANAGED_DISPLAY and hasattr(rtc, "checkpoint")
        if managed:
            for position in range(4):
                rtc.verify(started)
                require(field("flip_timeouts") == timeouts, "display timeout")
                guard.close()
                if not rtc.checkpoint(position, blank) or position == 3:
                    break
                # No blind re-entry. Bring up the panel and AoC every time,
                # verify the last sleep, then load a fresh one-shot module.
                idle(blank, rediscover=True)
                rtc.bluetooth_off()
                require(modem() == identity and phone_idle() == phone and not stopping,
                        "activity between sleeps")
                require(route() == "off" and "DSP is IDLE" in
                        run("./aocsh.py", "audio", "dsp_state"), "DSP busy after wake")
                require(read(wlan) == "disabled" and not os.path.exists(WIFI), "Wi-Fi returned")
                selection(PM, "none")
                selection(MODE, "s2idle")
                slot()
                load_guard(guard, rtc)
                started = display_cycle(identity, wlan, phone, blank, rtc)
    require(bluetooth() == bt and route() == mixer, "Bluetooth or EP6 not restored")
    # Wi-Fi and the panel may return while CP is finishing a transfer. Keep
    # the bounded idle check on both post-RTC paths. Preflight never waits.
    require(field("flip_timeouts") == timeouts and modem(after_rtc=rtc is not None) == identity,
            "display or modem")
    slot()
    if rtc is None:
        verify_core_test(started)
    elif managed:
        rtc.returned()
    else:
        rtc.verify(started)
        blank.check(rediscover=True)
        require(phone_idle() == phone and not stopping, "phone changed after resume")
        rtc.verify_frames()
        require(field("flip_timeouts") == timeouts and modem(after_rtc=True) == identity,
                "display or modem")
    require(not stopping, "interrupted")


def main(rtc=None):
    option = "--supervised-core" if rtc is None else "--supervised-rtc"
    if rtc is not None and rtc.seconds == 45:
        option += "45"
    require(sys.argv[1:] == [option], "requires " + option)
    require(os.geteuid() == 0 and os.uname().release == KERNEL and
            os.uname().version.split()[0] == "#11" and os.getenv("INVOCATION_ID"),
            "requires a Komodo #8 system service")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    os.chdir(BASE)
    modules = MODULES.copy()
    if rtc is not None:
        require(getattr(rtc, "retain_uart", False), "Bluetooth UART removal disabled")
        del modules["zuma_sleep-cp2.ko"]
        modules.update(rtc.files)
        rtc.preflight()
    for name, sha in modules.items():
        require(hashlib.sha256(Path(name).read_bytes()).hexdigest() == sha, "module checksum")
    with ExitStack() as stack:
        for name in ("komodo-blank", "zuma-test"):
            handle = stack.enter_context(open("/run/" + name + ".lock", "a"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        supervised(rtc)
    print("CP2 core test passed. CP online. No firmware sleep." if rtc is None
          else "CP2 RTC test passed. CP online.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit("CP2 failed: " + (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__))
