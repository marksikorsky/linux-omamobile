#!/usr/bin/python3
"""One supervised Komodo #8 core test. Run only in a transient system service.

Wi-Fi disconnects during the test. No firmware sleep, timer, module persistence,
modem commands or reboot. The lab module itself requests wake in syscore.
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
    "zuma_sleep-cp2.ko": "c2aaebf70417cf02e432e860bf3bf36c0f16b360976b73c9a461b50cf692e3ff",
    "komodo_amps.ko": "fb49cefdcba14f05496445b4c518a79c436de03ab8e2e6691a0fec72cfecf438",
    "km4_check.ko": "5a8695da23d9cd6025a5b805f5e9e6f38e94dc2a6f5cdacff529e52c075b2483",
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


def read(path):
    return Path(path).read_text().strip()


def write(path, value):
    # Don't create missing sysfs files. One syscall, no retries of 'mem'.
    data = (value + "\n").encode()
    with open(path, "r+b", buffering=0) as stream:
        require(stream.write(data) == len(data), "short write")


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
                read("/sys/module/gs_decon/parameters/screen_off") == "1", "panel active")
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
        require(self.sample() == self.initial and not stopping, "interrupted or input activity")


def slot():
    lines = run("komodo-bootctl", "check", "/dev/disk/by-partlabel/devinfo", "b")
    require("slot b successful: yes" in lines.splitlines(), "slot B")


def modem():
    require(read("/sys/devices/platform/cpif/modem_state") == "ONLINE", "CP offline")
    require(read("/sys/module/pcie_gs201_cp/parameters/elbi_order") == "2" and
            read("/sys/module/cpif/parameters/keep_link_up") == "0", "PCIe parameters")
    status = read(CP)
    require(re.search(r"^state: cp -, phy 1/0, link 0, atu 0(?:,|$)", status, re.M) and
            re.search(r"^faults: 0x0, ctrl irq off(?:,|$)", status, re.M), "PCIe not idle")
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
    require(read(BATTERY + "status") == "Discharging" and
            int(read(BATTERY + "capacity")) > 25, "battery")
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


def status(after=False):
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
    row("suspends ", f"suspends {n}, the SoC slept 0, stayed up {n}")
    row("cp2-core:", f"cp2-core: guard {n} smc errors 0")
    now = row("now: SoC", r"now: SoC down count (\d+), memory down count (\d+), firmware buffer found")
    zero = r"(?:0x)?0"
    if after:
        counts = row("last: SoC", r"last: SoC down count (\d+) -> (\d+), memory down count (\d+) -> (\d+)")
        require(counts == (now[0], now[0], now[1], now[1]), "firmware sleep detected")
        row("cycle:", rf"cycle: down 0x7ffcf stuck {zero} up 0x7ffcf refused {zero} "
                      rf"waits 0 last {zero} plane restored 1")
        row("restored interfaces:", "restored interfaces: 0x1fff")
        top = row("cp2:", r"cp2: in 0xd wake 0x[df] ready 0x[df] released 0x[df] final 0x[df] "
                          rf"lost {zero} errors {zero} top (0x[0-9a-f]+|0) -> (0x[0-9a-f]+|0)")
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


def core_once(identity, wlan, phone, blank):
    selection(PM, "none")
    selection(MODE, "s2idle")
    require(not os.path.exists(DEBUG + "pd_off"), "incompatible sleep module")
    before = status()
    power = blocks(aoc_notified=True)
    blank.check()
    try:
        write(PM, "core")
        selection(PM, "core")
        blank.check()
        write(MODE, "deep")
        idle(blank)
        require(read(wlan) == "disabled" and not os.path.exists(WIFI), "Wi-Fi powered")
        require(bluetooth() == "blocked", "Bluetooth powered")
        require(modem() == identity and status() == before, "changed before test")
        require(all(read(PARAM + k) == v for k, v in PARAMS.items()), "module parameters")
        # Block for at most two seconds if a wakeup source is active. The
        # kernel rejects the exact count below if another event intervened.
        wakes = run("timeout", "2", "cat", WAKE)
        unsigned(wakes, 32)
        generation = phone_generation()
        require(phone_idle() == phone, "telephony changed before core")
        blank.check(rediscover=True)
        selection(MODE, "deep")
        selection(PM, "core")
        cameras_idle()
        require(phone_generation() == generation and not stopping, "interrupted or phone changed")
        # Keep failures here outside the special EBUSY handling for mem.
        write(WAKE, wakes)
        # A touch IRQ need not have registered as a system wakeup yet.
        blank.check()
        selection(MODE, "deep")
        selection(PM, "core")
        started = int(time())
        require(phone_generation() == generation and not stopping, "interrupted or phone changed")
        try:
            write(STATE, "mem")
        except OSError as exc:
            if exc.errno != errno.EBUSY:
                raise
        else:
            raise RuntimeError("missing kernel wake request")
        selection(PM, "core")
        selection(MODE, "deep")
    finally:
        restore_modes()
    # EBUSY alone can mean an unrelated failure before syscore.
    require(status(True) == before, "sleep counts changed")
    resumed = blocks(aoc_notified=True)
    changed = [f"{k} {power[k]}->{resumed[k]}" for k in sorted(power) if power[k] != resumed[k]]
    require(not changed, "domain mismatch " + ", ".join(changed))
    require(modem() == identity, "modem changed")
    return started


def verify_core_test(started):
    # A later syscore callback may have failed after our wake request. Only
    # suspend_test(TEST_CORE) emits this marker on the path through syscore.
    messages = run("journalctl", "-k", "-b", "-q", "--no-pager", "-o", "cat",
                   f"--since=@{started}", "--grep=^PM: (suspend entry|suspend debug|"
                   "suspend exit|System core suspend callback)")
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


def panel(op):
    run("insmod", "./km4_check.ko", "op=" + str(op))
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


def check_module():
    require(not os.path.exists(DEBUG + "pd_off"), "incompatible sleep module")
    require(all(read(PARAM + k) == v for k, v in PARAMS.items()), "module parameters")
    status()
    blocks()


def supervised():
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
        run("insmod", "./zuma_sleep-cp2.ko", "cp_trial=1", "keep_display=1",
            "pd_cycle=0x7ffcf", "s2mpu_nr=13", "sleep_hint=6", "wakeup_int_en=0x180bf")
        undo.callback(run, "rmmod", "zuma_sleep")
        check_module()
        require(phone_idle() == phone and not stopping, "interrupted before Bluetooth")
        blank.check()
        if bt == "unblocked":
            undo.callback(run, "rfkill", "unblock", "bluetooth")
            run("rfkill", "block", "bluetooth")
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
        blank.check()
        undo.callback(panel, 3)
        panel(2)
        blank.check()
        undo.callback(blocks)
        undo.callback(run, "./aocsh.py", "ap_sleep_notify", "exiting")
        run("./aocsh.py", "ap_sleep_notify", "entering")
        started = core_once(identity, wlan, phone, blank)
    require(bluetooth() == bt and route() == mixer, "Bluetooth or EP6 not restored")
    require(field("flip_timeouts") == timeouts and modem() == identity, "display or modem")
    slot()
    verify_core_test(started)
    require(not stopping, "interrupted")


def main():
    require(sys.argv[1:] == ["--supervised-core"], "requires --supervised-core")
    require(os.geteuid() == 0 and os.uname().release == KERNEL and
            os.uname().version.split()[0] == "#8" and os.getenv("INVOCATION_ID"),
            "requires a Komodo #8 system service")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    os.chdir(BASE)
    for name, sha in MODULES.items():
        require(hashlib.sha256(Path(name).read_bytes()).hexdigest() == sha, "module checksum")
    with ExitStack() as stack:
        for name in ("komodo-blank", "zuma-test"):
            handle = stack.enter_context(open("/run/" + name + ".lock", "a"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        supervised()
    print("CP2 core test passed. CP online. No firmware sleep.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit("CP2 failed: " + (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__))
