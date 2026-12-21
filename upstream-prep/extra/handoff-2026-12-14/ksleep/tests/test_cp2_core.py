# SPDX-License-Identifier: GPL-2.0-only
"""No phone, sysfs or subprocesses. Simulate the whole supervised transaction."""
import errno
import hashlib
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cp2_core as core
import cp2_rtc as trial

WLAN = "/sys/class/regulator/r1/state"
CPIF = "/sys/devices/platform/cpif/modem_state"
RTC = "/sys/class/rtc/rtc0/wakealarm"
DPMS = "/sys/class/drm/card1-DSI-1/dpms"
KEY = "/sys/bus/platform/devices/gpio-keys/power/wakeup"
TOUCH = "/sys/bus/spi/drivers/synaptics-tcm/spi0.0"
INPUT = TOUCH + "/input/input7"
IRQ = "/sys/kernel/irq/117/"
COUNTS = IRQ + "per_cpu_count"
WAKE = "/sys/power/wakeup_count"
PCM = "/proc/asound/card0/pcm0p/sub0/status"
CAM = "/sys/kernel/debug/1c040000.csis/regs"
FRONT = CAM.replace("1c04", "1c0a")
TELE = CAM.replace("1c04", "1c06")
STATUS = core.DEBUG + "status"
BLOCKS = core.DEBUG + "blocks"
MARKERS = ("PM: suspend entry (deep)\nPM: suspend debug: Waiting for 5 second(s).\n"
           "PM: suspend exit")
BEFORE = """suspends 0, the SoC slept 0, stayed up 0
now: SoC down count 4, memory down count 31, firmware buffer found
cp2-core: guard 0 smc errors 0
cp2: in 0x0 wake 0x0 ready 0x0 released 0x0 final 0x0 lost 0x0 errors 0x0 top 0x0 -> 0x0"""
AFTER = """suspends 1, the SoC slept 0, stayed up 1
last: SoC down count 4 -> 4, memory down count 31 -> 31
cycle: down 0x7ffcf stuck 0x0 up 0x7ffcf refused 0x0 waits 0 last 0x0 plane restored 1
now: SoC down count 4, memory down count 31, firmware buffer found
restored interfaces: 0x1fff
cp2-core: guard 1 smc errors 0
cp2: in 0xd wake 0xf ready 0xd released 0xd final 0xd lost 0x0 errors 0x0 top 0x7a80 -> 0x7a80"""


class Board:
    def __init__(self):
        self.fs = {
            core.PM: "[none] core devices", core.MODE: "[s2idle] deep",
            core.BATTERY + "status": "Discharging", core.BATTERY + "capacity": "60",
            core.CP: "state: cp -, phy 1/0, link 0, atu 0\nfaults: 0x0, ctrl irq off",
            CPIF: "ONLINE", "/sys/module/pcie_gs201_cp/parameters/elbi_order": "2",
            "/sys/module/cpif/parameters/keep_link_up": "0",
            "/sys/module/gs_decon/parameters/screen_off": "1",
            KEY: "enabled", KEY + "_active": "0", KEY + "_active_count": "10",
            INPUT: "", INPUT + "/name": "Synaptics TouchComm Touchscreen",
            INPUT + "/inhibited": "0", IRQ + "actions": "spi0.0",
            COUNTS: "98,0,0,0,0,0,0,4294967295",
            "/sys/kernel/irq/118/actions": "spi0.01", WAKE: "41",
            "/sys/module/gs_dsim_cmd/parameters/allow_tx": "Y",
            "/sys/class/udc/usb0/state": "not attached",
            "/sys/bus/platform/devices/ufs0/spm_lvl": "5",
            "/sys/class/regulator/r1/name": "wlan-reg-on", WLAN: "enabled",
            "/sys/class/net/rmnet0/flags": "0x1002", DPMS: "Off", RTC: "", PCM: "closed",
            CAM: "not streaming", CAM.replace("1c04", "1c05"): "not streaming",
            STATUS: BEFORE, BLOCKS: "\n".join(k + " ON (configuration 0x1 status 0x1)"
                                             for k in sorted(core.DOMAINS)),
        }
        self.fs.update({core.PARAM + k: v for k, v in core.PARAMS.items()})
        self.rtc = None
        self.bt_attached = True
        self.frames = 61
        self.link = []
        self.bt, self.mix, self.wifi = "unblocked", "on", True
        self.awake, self.notify = True, False
        self.loaded, self.calls, self.writes = set(), [], []
        self.te = 10
        self.stats = "trigger_masked 1\nframe_start 15\nframe_done 15\nflip_timeouts 0"
        self.bound = True
        self.wake_error = None
        self.after = AFTER
        self.journal = MARKERS
        self.result = errno.EBUSY
        self.slot_ok = True
        self.busy = False
        self.phone = "a" * 64
        self.generation = lambda: 1
        self.pre = self.post = self.command = lambda *args: None

    def paths(self, pattern):
        from fnmatch import fnmatchcase
        return [f for f in self.fs if f.count("/") == pattern.count("/") and fnmatchcase(f, pattern)]

    def activity(self, event):
        if event == "reblank":
            # Display ran a frame and went dark again between two reads.
            self.stats = self.stats.replace(" 15", " 16")
        elif event == "start":
            self.stats = self.stats.replace("frame_start 15", "frame_start 16")
        elif event == "key":
            self.fs[KEY + "_active_count"] = "11"
        elif event == "touch":
            self.fs[COUNTS] = "98,0,0,0,0,0,0,0"
        elif event == "reset":
            self.fs[COUNTS] = "97,1,0,0,0,0,0,4294967295"
        else:
            raise AssertionError(event)

    def exists(self, path):
        if path in (trial.BT + trial.SERIAL, trial.HCI):
            return self.bt_attached
        if path == core.WIFI:
            return self.wifi
        return path in self.fs or path in {"/sys/module/" + m for m in self.loaded}

    def read(self, path):
        if path == core.CP and self.link:
            return self.link.pop(0)
        if path == core.DECON:
            self.te += int(self.awake)
            return f"{self.stats}\nhw_te_cnt 0x{self.te:08x}"
        if path not in self.fs:
            raise FileNotFoundError(path)
        return self.fs[path]

    def write(self, path, value):
        self.writes.append((path, value))
        if path == WAKE:
            if self.wake_error or value != self.fs[WAKE]:
                raise OSError(self.wake_error or errno.EINVAL, "wakeup pending")
            self.pre(path, value)
        elif self.rtc and path in (trial.BT + "bind", trial.BT + "unbind"):
            raise AssertionError("must not detach or rebind the Bluetooth UART")
        elif self.rtc and path in (trial.CONSOLE, trial.WDT, RTC):
            self.fs[path] = "" if path == RTC and value == "0" else value
            self.pre(path, value)
        elif path == core.STATE:
            assert value == "mem" and self.fs[core.MODE] == "[deep]"
            assert ("[none]" if self.rtc else "[core]") in self.fs[core.PM].split()
            if self.rtc:
                assert self.bt_attached and self.rtc.retain_uart
                assert self.fs[trial.WDT] == "Y" and self.fs[trial.CONSOLE] == "N"
                assert self.fs[RTC] == str(1000 + self.rtc.seconds)
                assert self.fs[trial.RTC + "since_epoch"] == "1000"
                self.fs[trial.RTC + "since_epoch"] = self.fs[RTC]
                self.fs["/proc/uptime"] = f"{101+self.rtc.seconds}.05 0"
            assert self.writes[-2] == (WAKE, self.fs[WAKE])
            assert not self.awake and self.notify and self.mix == "off" and self.bt == "blocked"
            assert not self.wifi and "zuma_sleep" in self.loaded
            self.fs[STATUS] = self.after
            self.post()
            if self.result:
                raise OSError(self.result, "mock state write")
        else:
            assert (path, value) in {(core.MODE, "s2idle"), (core.MODE, "deep"),
                                     (core.PM, "core"), (core.PM, "none")}
            self.fs[path] = "[" + value + "]"
            self.pre(path, value)

    def run(self, name, *args):
        self.calls.append((name, *args))
        self.command(name, *args)
        if self.rtc and name == "sync":
            return ""
        if self.rtc and name == "bash":
            assert args == ("./check-display.sh",) and self.bt_attached and self.wifi
            return f"frames/s=61 frame_done/s={self.frames} TE/s=61 missed=0 frames while blanked=0"
        if self.rtc and name == "i2ctransfer":
            return "0x01 0x00 0x10 0x00" if self.fs[STATUS] == BEFORE else "0x00 0x00 0xf0 0xef"
        if name == "timeout":
            assert args == ("2", "cat", WAKE)
            return self.read(WAKE)
        if name == "./phone_idle.py":
            if self.phone is None:
                raise RuntimeError("busy")
            return self.phone
        if name == "journalctl":
            assert args[-1].startswith("--grep=^PM:") and args[-2].startswith("--since=@")
            return self.journal
        if name == "komodo-bootctl":
            return "slot b successful: " + ("yes" if self.slot_ok else "no")
        if name == "systemctl":
            if args[0] == "is-active":
                return ""
            assert args[0] == "show"
            if args[-1] == "omamobile-sit-data.service":
                return "active" if self.busy else "inactive"
            return "MainPID=123\nNRestarts=0"
        if name == "rfkill":
            if args[0] == "-n":
                return "bluetooth    " + self.bt
            self.bt = args[0] + "ed"
        elif name == "amixer":
            if "cget" in args:
                return ": values=" + self.mix
            self.mix = args[-1]
        elif name == "ip":
            return "default via 192.0.2.1 dev wlan0" if self.wifi else ""
        elif name == "ping":
            assert self.wifi and "-I" in args
        elif name == "./wifi.sh":
            self.wifi = args[0] == "on"
            self.fs[WLAN] = "enabled" if self.wifi else "disabled"
        elif name == "./aocsh.py":
            if args[0] == "audio":
                assert not self.notify
                return "DSP is IDLE"
            assert args[0] == "ap_sleep_notify"
            self.notify = args[1] == "entering"
        elif name == "modprobe":
            self.loaded.add(args[0])
        elif name == "insmod":
            module = Path(args[0]).stem.removesuffix("-cp2-rtc").removesuffix("-cp2").removesuffix("-ffc")
            if module == "km4_check":
                self.awake = args[1] == "op=3"
                if self.awake and self.rtc:
                    assert args[0] == self.rtc.panel_module
            if module == "zuma_sleep":
                assert "cp_trial=1" in args
                if self.rtc:
                    assert args[:3] == self.rtc.args
                else:
                    assert args[0] == "./zuma_sleep-cp2.ko"
            self.loaded.add(module)
        elif name == "rmmod":
            self.loaded.remove(args[0])
        else:
            raise AssertionError(name)
        return ""


class Transaction(unittest.TestCase):
    cases = failures_expected = 0

    @classmethod
    def tearDownClass(cls):
        print(f"{cls.cases} simulated cp2 transactions, {cls.failures_expected} expected errors",
              file=sys.stderr)

    def execute(self, board, *, fail=False, count=0, exit_failed=False, pm_stuck=False):
        bt, mix = board.bt, board.mix
        path = SimpleNamespace(exists=board.exists, islink=lambda p:
                               (p == TOUCH and board.bound) or
                               (p == trial.BT + trial.SERIAL and board.bt_attached),
                               isdir=lambda p: p == trial.HCI and board.bt_attached)
        os_mock = SimpleNamespace(path=path, R_OK=os.R_OK, W_OK=os.W_OK,
                                  access=lambda p, flags: p == WAKE and board.exists(p))
        with patch.multiple(core, read=board.read, write=board.write, run=board.run,
                            sleep=lambda _: None, os=os_mock, stopping=False,
                            phone_generation=board.generation,
                            glob=SimpleNamespace(glob=board.paths)):
            if fail:
                with self.assertRaises((RuntimeError, OSError)):
                    core.supervised(board.rtc)
            else:
                core.supervised(board.rtc)
        self.assertEqual(board.writes.count((core.STATE, "mem")), count)
        self.assertEqual(board.loaded, set())
        self.assertEqual((board.bt, board.mix), (bt, mix))
        self.assertTrue(board.wifi and board.awake and board.bt_attached)
        self.assertEqual(board.notify, exit_failed)
        if board.rtc:
            self.assertEqual((board.fs[trial.WDT], board.fs[trial.CONSOLE]), ("N", "Y"))
            self.assertNotIn(board.fs[RTC], ("1018", "1045"))
        if pm_stuck:
            self.assertNotIn((core.PM, "none"), board.writes)
            self.assertEqual(board.fs[core.PM], "[core]")
        elif (core.MODE, "deep") in board.writes or (core.PM, "core") in board.writes:
            self.assertLess(board.writes.index((core.MODE, "s2idle")), board.writes.index((core.PM, "none")))
            self.assertEqual((board.fs[core.PM], board.fs[core.MODE]), ("[none]", "[s2idle]"))
        Transaction.cases += 1
        Transaction.failures_expected += int(fail)

    def test_deep_rtc(self):
        from contextlib import redirect_stdout
        import io
        for case in ("ok", "replaced", "late", "touch", "pending", "busy", "mif", "soc",
                     "cp", "hold", "clock", "abort", "gpio", "top", "pm", "owner", "charger",
                     "no_frames", "bt_return", "bt_error", "long", "late45", "early_aoc",
                     "late_aoc_off", "lost_hsi", "lost_nocl", "cp_wake", "cp_fault", "cp_stuck",
                     "wifi_cp", "frame_cp", "frame_fault", "frame_stuck"):
            b = Board()
            b.rtc = trial.Trial(45 if case in ("long", "late45", "early_aoc") else 18)
            b.fs.update({core.PARAM + k: v for k, v in b.rtc.params.items()})
            b.fs.update({trial.WDT: "N", trial.CONSOLE: "Y", trial.RTC + "since_epoch": "1000",
                         "/proc/uptime": "100.00 0"})
            b.result = 0
            b.journal = "PM: suspend entry (deep)\nPM: suspend exit"
            b.after = (AFTER.replace("slept 0, stayed up 1", "slept 1, stayed up 0")
                       .replace("4 -> 4", "4 -> 5").replace("31 -> 31", "31 -> 33")
                       .replace("count 4, memory down count 31", "count 5, memory down count 33")
                       .replace("guard 1", "guard 2").replace("lost 0x0", "lost 0xf")
                       .replace("0x7a80 -> 0x7a80", "0x0 -> 0xfff3"))
            def pre(path, value):
                if path == WAKE:
                    if case == "bt_return": b.bt = "unblocked"
                    if case == "replaced": b.fs[RTC] = "2011"
                    if case == "late": b.fs[trial.RTC + "since_epoch"] = "1016"
                    if case == "late45": b.fs[trial.RTC + "since_epoch"] = "1007"
                    if case == "touch": b.activity("touch")
                    if case == "charger": b.fs[core.BATTERY + "status"] = "Charging"
                    if case == "pm": b.fs[core.PM] = "[core]"
            b.pre = pre
            if case == "bt_error":
                def fail_block(name, *args):
                    if name == "rfkill" and args == ("block", "bluetooth"):
                        raise OSError(errno.EIO, "BT failure")
                b.command = fail_block
            if case == "busy": b.fs[RTC] = "2011"
            if case == "owner": b.fs[core.PARAM+"rtc_owner"] = "1"
            if case == "pending": b.wake_error = errno.EBUSY
            if case == "mif": b.after = b.after.replace("33", "31")
            if case == "soc": b.after = b.after.replace("5", "4")
            if case == "cp": b.post = lambda: b.fs.update({CPIF: "OFFLINE"})
            if case == "hold": b.after = b.after.replace("wake 0xf", "wake 0x8")
            if case == "clock": b.after = b.after.replace("guard 2", "guard 1")
            if case == "abort": b.result = errno.EBUSY
            if case == "gpio": b.after = b.after.replace("errors 0x0", "errors 0x400")
            if case == "top": b.after = b.after.replace("0xfff3", "0x0")
            if case == "no_frames": b.frames = 0
            if case in ("early_aoc", "lost_hsi", "lost_nocl"):
                initial = b.fs[BLOCKS]
                def command(name, *args):
                    if name == "./aocsh.py" and args == ("ap_sleep_notify", "entering"):
                        b.fs[BLOCKS] = initial.replace("aoc ON", "aoc off")
                b.command = command
                domain = {"lost_hsi": "hsi1", "lost_nocl": "nocl0"}.get(case, "unused")
                b.post = lambda: b.fs.update({BLOCKS: initial.replace(domain + " ON", domain + " off")})
            if case == "late_aoc_off":
                b.post = lambda: b.fs.update({BLOCKS: b.fs[BLOCKS].replace("aoc ON", "aoc off")})
            if case in ("cp_wake", "cp_fault", "cp_stuck"):
                active = b.fs[core.CP].replace("irq off", "irq on").replace("link 0", "link 1")
                if case == "cp_fault": active = active.replace("0x0", "0x1")
                b.post = lambda: b.link.extend([active] * (21 if case == "cp_stuck" else 3))
            if case in ("wifi_cp", "frame_cp", "frame_fault", "frame_stuck"):
                active = b.fs[core.CP].replace("irq off","irq on").replace("link 0","link 1")
                if case == "frame_fault": active = active.replace("0x0","0x1")
                def wake_during_restore(name, *args):
                    trigger = (name == "./wifi.sh" and args == ("on",) if case == "wifi_cp"
                               else name == "bash" and args == ("./check-display.sh",))
                    if trigger: b.link.extend([active] * (21 if case == "frame_stuck" else 3))
                b.command = wake_during_restore
            sent = case in ("ok", "long", "mif", "soc", "cp", "hold", "clock", "abort", "gpio", "top",
                            "no_frames", "early_aoc", "late_aoc_off", "lost_hsi", "lost_nocl",
                            "cp_wake", "cp_fault", "cp_stuck", "wifi_cp", "frame_cp",
                            "frame_fault", "frame_stuck")
            with self.subTest(case=case), redirect_stdout(io.StringIO()) as output:
                ok = ("ok", "long", "early_aoc", "cp_wake", "wifi_cp", "frame_cp")
                self.execute(b, fail=case not in ok, count=int(sent))
                if case in ("cp_fault","frame_fault"): self.assertEqual(len(b.link), 2)
                if case in ("wifi_cp","frame_cp","frame_stuck"): self.assertFalse(b.link)
                self.assertEqual(b.fs[RTC], "2011" if case in ("replaced", "busy") else "")
                if sent:
                    self.assertIn("ticks=4128", output.getvalue())
                    self.assertIn("CP2 trace cp2:", output.getvalue())

    def test_complete(self):
        for bt in ("blocked", "unblocked"):
            for mix in ("on", "off"):
                b = Board()
                b.bt, b.mix = bt, mix
                with self.subTest(bt=bt, mix=mix):
                    self.execute(b, count=1)
                    self.assertEqual(b.writes, [(core.PM, "core"), (core.MODE, "deep"),
                                               (WAKE, "41"), (core.STATE, "mem"),
                                               (core.MODE, "s2idle"), (core.PM, "none")])

    def test_aoc_off_only_between_sleep_notifications(self):
        for domain, restored in (("aoc", True), ("aoc", False), ("hsi1", True), ("hsi2", True)):
            b = Board()
            initial = b.fs[BLOCKS]
            def command(name, *args):
                if name != "./aocsh.py":
                    return
                if args == ("ap_sleep_notify", "entering"):
                    b.fs[BLOCKS] = initial.replace(domain + " ON", domain + " off")
                if args == ("ap_sleep_notify", "exiting") and restored:
                    b.fs[BLOCKS] = initial
            b.command = command
            with self.subTest(domain=domain, restored=restored):
                self.execute(b, fail=domain != "aoc" or not restored, count=int(domain == "aoc"))
        b = Board()
        b.fs[BLOCKS] = b.fs[BLOCKS].replace("aoc ON", "aoc off")
        self.execute(b, fail=True)
        self.assertFalse(b.writes)

    def test_preflight(self):
        for key, value in [(CPIF, "CRASH_EXIT"), (core.CP, "faults: 0x1"), (PCM, "RUNNING"),
                           (CAM, "active"), (DPMS, "On"), (core.BATTERY + "capacity", "25"),
                           (RTC, "33"), (core.PM, "[freezer]"), (core.MODE, "[deep]"),
                           ("/sys/class/bluetooth/hci0/hci0:3", "active"),
                           ("/sys/class/net/rmnet0/flags", "0x1003"), (BLOCKS, "ispfe ON "),
                           (STATUS, BEFORE.replace("cp2-core:", "legacy:")),
                           (core.DEBUG + "pd_off", ""), ("sleep-bringup", "")]:
            b = Board()
            b.fs[key] = value
            with self.subTest(key=key):
                self.execute(b, fail=True)
                self.assertFalse(b.writes)
        for attr in ("slot_ok", "busy"):
            b = Board()
            setattr(b, attr, not getattr(b, attr))
            self.execute(b, fail=True)
            self.assertFalse(b.writes)

    def test_activity(self):
        # Every event leaves DPMS Off, trigger_masked 1 and screen_off 1.
        # Require the earliest rollback, including before arming pm_test.
        for phase in ("preflight", "amps", "driver", "probe", "wifi", "panel",
                      "notify", "core", "deep", "final"):
            for event in ("reblank", "start", "key", "touch", "reset"):
                b = Board()
                injected = []

                def inject(step):
                    if phase == step:
                        injected.append(step)
                        b.activity(event)

                def during(name, *args):
                    if name == "./phone_idle.py":
                        inject({1: "preflight", 3: "probe", 4: "final"}.get(b.calls.count((name,))))
                    elif name == "insmod" and args[0] == "./komodo_amps.ko":
                        inject("amps")
                    elif name == "insmod" and "cp_trial=1" in args:
                        inject("driver")
                    elif name == "./wifi.sh" and args == ("off",):
                        inject("wifi")
                    elif name == "insmod" and "op=2" in args:
                        inject("panel")
                    elif name == "./aocsh.py" and "entering" in args:
                        inject("notify")

                b.command = during
                b.pre = lambda path, value: inject(value)
                with self.subTest(phase=phase, event=event):
                    self.execute(b, fail=True)
                    self.assertEqual(injected, [phase])
                    if phase == "preflight":
                        self.assertFalse(any(c[0] in ("modprobe", "insmod") for c in b.calls))
                    if phase == "amps":
                        self.assertFalse(any("cp_trial=1" in c for c in b.calls))
                    if phase in ("preflight", "amps", "driver"):
                        self.assertNotIn(("rfkill", "block", "bluetooth"), b.calls)
                    if phase in ("preflight", "amps", "driver", "probe"):
                        self.assertNotIn(("./wifi.sh", "off"), b.calls)
                    else:
                        self.assertIn(("./wifi.sh", "on"), b.calls)
                    if phase == "wifi":
                        self.assertFalse(any("op=2" in c for c in b.calls))
                    if phase == "panel":
                        self.assertFalse(any("entering" in c for c in b.calls))
                    if phase not in ("core", "deep", "final"):
                        self.assertEqual(b.writes, [])
                    if phase == "core":
                        self.assertNotIn((core.MODE, "deep"), b.writes)
                    self.assertNotIn((WAKE, "41"), b.writes)

    def test_unreliable_observation(self):
        for path, value in [(KEY, "disabled"), (KEY + "_active", "1"), (KEY + "_active", ""),
                            (KEY + "_active_count", "bad"), (KEY + "_active_count", None),
                            (INPUT + "/name", "other"), (INPUT + "/inhibited", "1"),
                            (TOUCH + "/input/input8", ""), (IRQ + "actions", None),
                            (IRQ + "actions", "spi0.0,other"), ("/sys/kernel/irq/118/actions", "spi0.0"),
                            (COUNTS, None), (COUNTS, "0,0,0,0,0,0,0"), (COUNTS, "98,0,0,0,0,0,0,-1"),
                            (COUNTS, "98,0,0,0,0,0,0,4294967296"), (TOUCH, None)]:
            for phase in ("preflight", "final"):
                b = Board()

                def change():
                    if path == TOUCH:
                        b.bound = False
                    elif value is None:
                        del b.fs[path]
                    else:
                        b.fs[path] = value

                def inject(name, *args):
                    if name == "./phone_idle.py" and b.calls.count((name,)) == 4:
                        change()

                if phase == "preflight":
                    change()
                else:
                    b.command = inject
                with self.subTest(path=path, value=value, phase=phase):
                    self.execute(b, fail=True)
                    if phase == "preflight":
                        self.assertFalse(any(c[0] in ("modprobe", "insmod") for c in b.calls))
                    else:
                        self.assertIn(("./wifi.sh", "on"), b.calls)
                        self.assertNotIn((WAKE, "41"), b.writes)
        for bad in ("frame_done -1", "frame_done 15\nframe_done 15", "", "frame_done 0x3",
                    "frame_done 18446744073709551616", "frame_done 15\ntrigger_masked 0"):
            b = Board()
            b.stats = b.stats.replace("frame_done 15", bad)
            with self.subTest(stats=bad):
                self.execute(b, fail=True)
                self.assertFalse(any(c[0] == "insmod" for c in b.calls))

    def test_key_during_bluetooth(self):
        b = Board()
        def press(name, *args):
            if name == "rfkill" and args == ("block", "bluetooth"):
                b.activity("key")
        b.command = press
        self.execute(b, fail=True)
        self.assertIn(("rfkill", "unblock", "bluetooth"), b.calls)
        self.assertFalse(any(c[0] == "amixer" and "cset" in c for c in b.calls))
        self.assertNotIn(("./wifi.sh", "off"), b.calls)

    def test_wakeup_commit(self):
        b = Board()
        del b.fs[WAKE]
        self.execute(b, fail=True)
        self.assertFalse(any(c[0] in ("modprobe", "insmod") for c in b.calls))

        for fault in ("timeout", "garbled", "overflow", "changed", "busy"):
            b = Board()

            def during(name, *args):
                if name == "timeout" and fault == "timeout":
                    raise RuntimeError("wakeup source active")
                if name == "./phone_idle.py" and b.calls.count((name,)) == 4 and fault == "changed":
                    b.fs[WAKE] = "42"

            b.command = during
            if fault == "garbled":
                b.fs[WAKE] = "10\n11"
            if fault == "overflow":
                b.fs[WAKE] = "4294967296"
            if fault == "busy":
                b.wake_error = errno.EBUSY
            with self.subTest(fault=fault):
                self.execute(b, fail=True)
                self.assertEqual([v for p, v in b.writes if p == WAKE],
                                 ["41"] if fault in ("changed", "busy") else [])
                self.assertIn(("./wifi.sh", "on"), b.calls)

        for event in ("reblank", "start", "key", "touch", "reset", "on", "signal", "unmask",
                      "pm", "mode", "phone"):
            b = Board()

            def commit(path, value):
                if path != WAKE:
                    return
                if event == "signal":
                    core.stop(None, None)
                elif event == "on":
                    b.fs[DPMS] = "On"
                elif event == "unmask":
                    b.stats = b.stats.replace("trigger_masked 1", "trigger_masked 0")
                elif event == "pm":
                    b.fs[core.PM] = "[none]"
                elif event == "mode":
                    b.fs[core.MODE] = "[s2idle]"
                elif event == "phone":
                    b.phone = "b" * 64
                else:
                    b.activity(event)

            b.pre = commit
            if event == "phone":
                b.generation = lambda: b.phone
            with self.subTest(late=event):
                self.execute(b, fail=True)
                self.assertEqual(b.writes.count((WAKE, "41")), 1)
                self.assertIn(("./wifi.sh", "on"), b.calls)

    def test_atomic_publication(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            with patch.object(core, "PHONE_STATE", path):
                with self.assertRaises(FileNotFoundError):
                    core.phone_generation()
                path.write_text("{}")
                stamp = core.phone_generation()
                self.assertEqual(core.phone_generation(), stamp)
                tmp = path.with_suffix(".tmp")
                tmp.write_text("{}")
                tmp.replace(path)
                self.assertNotEqual(core.phone_generation(), stamp)
                path.rename(tmp)
                path.symlink_to(tmp)
                with self.assertRaises(RuntimeError):
                    core.phone_generation()

    def test_final_publication(self):
        b = Board()
        b.generation = iter((1, 2)).__next__
        self.execute(b, fail=True)
        self.assertIn(("./wifi.sh", "on"), b.calls)

    def test_telephony(self):
        for phase in ("preflight", "before-bt", "before-wifi", "before-core"):
            for signal in (None, "b" * 64, "invalid"):
                if phase == "preflight" and signal == "b" * 64:
                    continue
                b = Board()
                def inject(name, *args):
                    if ((phase == "before-bt" and name == "insmod" and "cp_trial=1" in args)
                            or (phase == "before-wifi" and name == "./aocsh.py" and "dsp_state" in args)):
                        b.phone = signal
                b.command = inject
                if phase == "preflight":
                    b.phone = signal
                if phase == "before-core":
                    b.pre = lambda path, mode: setattr(b, "phone", signal) if mode == "deep" else None
                with self.subTest(phase=phase, busy=signal is None, malformed=signal == "invalid"):
                    self.execute(b, fail=True)
                    if phase == "preflight":
                        self.assertFalse(any(c[0] == "insmod" for c in b.calls))
                    if phase in ("preflight", "before-bt"):
                        self.assertNotIn(("rfkill", "block", "bluetooth"), b.calls)
                    if phase != "before-core":
                        self.assertNotIn(("./wifi.sh", "off"), b.calls)
                    else:
                        self.assertIn(("./wifi.sh", "on"), b.calls)

    def test_extra_receivers(self):
        def four():
            board = Board()
            for path in (FRONT, TELE):
                board.fs[path] = "not streaming"
                board.fs["/sys/bus/platform/devices/" + Path(path).parent.name] = ""
            return board

        self.execute(four(), count=1)
        for path in (FRONT, TELE):
            b = four()
            del b.fs[path]
            self.execute(b, fail=True)
            self.assertFalse(b.writes)
            b = Board()
            b.fs[path] = "streaming"
            self.execute(b, fail=True)
            self.assertFalse(b.writes)
            b = four()
            def activate(_, mode):
                if mode == "deep":
                    b.fs[path] = "streaming"
            b.pre = activate
            self.execute(b, fail=True)
        b = four()
        b.fs[FRONT] = "not streaming\nactive"
        self.execute(b, fail=True)

    def test_change_during_preparation(self):
        for key, value in [(core.PM, "[none]"), (core.MODE, "[s2idle]"), (CPIF, "OFFLINE"),
                           (RTC, "1"), (CAM, "active"), (PCM, "busy"), (WLAN, "enabled"),
                           (DPMS, "On"), (STATUS, AFTER), (core.BATTERY + "status", "Charging")]:
            b = Board()
            def change(path, mode):
                if mode == "deep":
                    b.fs[key] = value
            b.pre = change
            with self.subTest(key=key):
                self.execute(b, fail=True)
        for param in core.PARAMS:
            b = Board()
            b.fs[core.PARAM + param] = "invalid"
            with self.subTest(param=param):
                self.execute(b, fail=True)

    def test_reject_false_success(self):
        for old, bad in [("guard 1", "guard 0"), ("smc errors 0", "smc errors 1"),
                         ("suspends 1", "suspends 2"), ("slept 0", "slept 1"),
                         ("4 -> 4", "4 -> 5"), ("31 -> 31", "31 -> 32"),
                         ("stuck 0x0", "stuck 0x1"), ("waits 0", "waits 1"),
                         ("up 0x7ffcf", "up 0x3ffcf"), ("plane restored 1", "plane restored 0"),
                         ("0x1fff", "0xfff"), ("lost 0x0", "lost 0x1"), ("errors 0x0", "errors 0x400"),
                         ("-> 0x7a80", "-> 0x0"), ("found", "missing"),
                         ("in 0xd", "in 0xf"), ("wake 0xf", "wake 0x8"), ("ready 0xd", "ready 0xc"),
                         ("released 0xd", "released 0x9"), ("final 0xd", "final 0x5")]:
            b = Board()
            b.after = AFTER.replace(old, bad)
            self.assertNotEqual(b.after, AFTER)
            with self.subTest(field=old):
                self.execute(b, fail=True, count=1)
        for state in (BEFORE, AFTER + "\n" + AFTER):
            b = Board()
            b.after = state
            self.execute(b, fail=True, count=1)

    def test_postflight(self):
        for journal in ("", MARKERS.replace("deep", "s2idle"), MARKERS + "\n" + MARKERS,
                        "PM: suspend entry (deep)\nPM: System core suspend callback failed.\nPM: suspend exit"):
            b = Board()
            b.journal = journal
            self.execute(b, fail=True, count=1)
        for key, value in [(CPIF, "CRASH_EXIT"), (core.MODE, "[s2idle]"), (core.PM, "[none]"),
                           (BLOCKS, Board().fs[BLOCKS].replace("nocl0 ON", "nocl0 off"))]:
            b = Board()
            b.post = lambda: b.fs.update({key: value})
            with self.subTest(key=key):
                self.execute(b, fail=True, count=1)
        for result in (0, errno.EIO, errno.EINVAL):
            b = Board()
            b.result = result
            self.execute(b, fail=True, count=1)

    def test_signal_and_io_failure(self):
        b = Board()
        b.pre = lambda path, mode: core.stop(None, None) if mode == "deep" else None
        self.execute(b, fail=True)
        for target in ("core", "deep"):
            b = Board()
            def fail_write(path, value):
                if value == target:
                    raise OSError(errno.EIO, "mock write")
            b.pre = fail_write
            self.execute(b, fail=True)
        for command, target in (("amixer", "off"), ("./wifi.sh", "off"),
                                ("./aocsh.py", "entering"), ("./aocsh.py", "exiting"),
                                ("insmod", "op=2"), ("rfkill", "block")):
            b = Board()
            def fail_command(name, *args):
                if name == command and target in args:
                    raise RuntimeError("mock command")
            b.command = fail_command
            with self.subTest(command=command, target=target):
                self.execute(b, fail=True, count=int(target == "exiting"),
                             exit_failed=target == "exiting")

    def test_rollback_failures(self):
        for target in ("s2idle", "none"):
            b = Board()
            def transient(path, value):
                if value == target and b.writes.count((path, value)) == 1:
                    raise OSError(errno.EIO, "temporary fault")
            b.pre = transient
            self.execute(b, fail=True, count=1)
        b = Board()
        def stuck(path, value):
            if value == "s2idle":
                b.fs[core.MODE] = "[deep]"
                raise OSError(errno.EIO, "unrecoverable mode write")
        b.pre = stuck
        self.execute(b, fail=True, count=1, pm_stuck=True)

    def test_lab_module_checksums(self):
        for name, sha in core.MODULES.items():
            self.assertEqual(hashlib.sha256((ROOT / ".build" / name).read_bytes()).hexdigest(), sha)

    def test_no_automatic_entry(self):
        for args in ([], ["--deep"], ["--supervised-core", "2"]):
            with patch.object(sys, "argv", ["cp2_core.py", *args]):
                with self.assertRaises(RuntimeError):
                    core.main()


if __name__ == "__main__":
    unittest.main()
