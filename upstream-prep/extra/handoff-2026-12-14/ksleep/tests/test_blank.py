# SPDX-License-Identifier: GPL-2.0-only
"""Run the real Bash control flow against an isolated fake board. See check-blank.sh."""
import fcntl
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest

LAB = Path("/lab")
FIXTURE = LAB / "tests/blank-fixture.sh"
if not FIXTURE.exists() or os.geteuid() != 65534 or not Path("/.dockerenv").exists():
    raise SystemExit("Use ./tests/check-blank.sh")

STATS = "/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats"
KEY = "/sys/bus/platform/devices/gpio-keys/power/wakeup"
MODE = "/sys/module/gs_decon/parameters/screen_off"
RTC = "/sys/class/rtc/rtc0/wakealarm"
PCM = "/proc/asound/card0/pcm0/sub0/status"
FRONT = "/sys/kernel/debug/1c0a0000.csis/regs"
TELE = "/sys/kernel/debug/1c060000.csis/regs"
WORK = "/var/lib/k1214/"
TOUCH = "/sys/bus/spi/drivers/synaptics-tcm/spi0.0"
IRQ = "/sys/kernel/irq/116/"
INPUT = "/touch/input/input7/"


class Board:
    def __init__(self, root, profile, fault, dry=False, meter=False, initial=0):
        self.root, self.profile, self.fault = Path(root), profile, fault
        self.env = dict(PATH="/usr/bin:/bin", BASH_ENV=str(FIXTURE), FAKE_ROOT=root,
                        PROFILE=profile, FAULT=fault, KOMODO_BLANK_PROFILE=profile,
                        KOMODO_CORE_TEST=str(int(dry)), KOMODO_METER=str(int(meter)))
        fields = {
            "/events": "", "/bt": "unblocked", "/mix": "on", "/panel": "on", "/count": "41",
            "/phone": "busy" if fault == "phone-busy" else "idle",
            "/sys/power/wakeup_count": "41", "/sys/power/pm_wakeup_irq": "57",
            "/sys/power/pm_test": "[none]", "/sys/power/mem_sleep": "[s2idle]",
            "/sys/power/state": "", "/run/komodo-blank.lock": "", "/run/zuma-test.lock": "",
            "/sys/devices/platform/cpif/modem_state": "ONLINE", KEY: "enabled", MODE: str(initial),
            KEY + "_active_count": "10", KEY + "_active": "0",
            INPUT + "inhibited": "0", INPUT + "name": "Synaptics TouchComm Touchscreen",
            IRQ + "actions": "spi0.0", IRQ + "per_cpu_count": "98,0,0,0,0,0,0,4294967295",
            "/sys/kernel/irq/118/actions": "spi0.01",
            "/sys/kernel/irq/118/per_cpu_count": "0,0,0,0,0,0,0,0",
            "/sys/class/power_supply/max77779-battery/status": "Discharging",
            "/sys/class/power_supply/max77779-battery/capacity": "61",
            "/sys/class/power_supply/max77779-battery/charge_now": "800000",
            "/sys/class/power_supply/max77779-battery/current_avg": "-31800",
            "/sys/class/drm/card1-DSI-1/dpms": "Off" if fault == "no-edge" else "On",
            STATS: "trigger_masked 1\nframe_start 15\nframe_done 15\nhw_te_cnt 0x00000003\nflip_timeouts 0",
            "/sys/module/pcie_gs201_cp/parameters/elbi_order": "2",
            "/sys/kernel/debug/gs201-pcie-cp/status":
                "state: cp -, phy 1/0, link 0, atu 0\nfaults: 0x0, ctrl irq off",
            "/sys/bus/i2c/devices/4-0036/name": "max77779-fg",
            "/sys/bus/i2c/devices/4-0036/of_node/shunt-resistor-micro-ohms": b"\0\0\x07\xd0",
            "/sys/bus/platform/devices/ufs0/spm_lvl": "5",
            "/sys/class/udc/control/state": "not attached", "/dev/acd-debug": "",
            "/sys/bus/platform/drivers/gs201-pcie/13120000.pcie": "",
            "/sys/kernel/debug/1c040000.csis/regs": "not streaming",
            "/sys/kernel/debug/1c050000.csis/regs": "not streaming",
            "/sys/class/regulator/r1/name": "wlan-reg-on", "/sys/class/regulator/r1/state": "enabled",
            "/sys/module/printk/parameters/console_suspend": "Y",
            "/sys/module/s3c2410_wdt/parameters/keep_in_suspend": "N",
            "/sys/module/gs_dsim_cmd/parameters/allow_tx": "Y", RTC: "",
            "/sys/class/rtc/rtc0/since_epoch": "1000", "/proc/uptime": "100.00 0.00",
            "/proc/interrupts": "81: 0 0 0 0 0 0 0 0 cs35l41", PCM: "closed",
            "/sys/kernel/debug/zuma_sleep/status": "suspends 0, the SoC slept 0, stayed up 0",
            "/sys/kernel/debug/zuma_sleep/lpm_apply": "0 of 12 differ",
            "/sys/kernel/debug/zuma_sleep/fwstats": "mode sleep: 0",
            "/sys/kernel/debug/zuma_sleep/blocks": "ispfe ON (configuration 0x1 status 0x1)",
            "/serial/of_node/compatible": b"brcm,bcm4390-bt\0", "/sys/class/bluetooth/hci0/present": "",
            WORK + "km4_check.ko": "", WORK + "komodo_meter.ko": "",
        }
        if profile == "light":
            fields["/sys/module/cpif/parameters/keep_link_up"] = "0"
            fields["/run/omamobile-sit/state.json"] = "{}"
        else:
            fields[WORK + "sleep-bringup"] = ""
        if fault == "touch-shared":
            fields[IRQ + "actions"] = "spi0.0,other"
        if fault == "touch-duplicate":
            fields["/sys/kernel/irq/118/actions"] = "spi0.0"
        if fault == "touch-missing":
            del fields[IRQ + "actions"]
        if fault == "touch-bad":
            fields[IRQ + "per_cpu_count"] = "98,0,0,0,0,0,0,bad"
        if fault == "touch-short":
            fields[IRQ + "per_cpu_count"] = "98,0,0,0,0,0,0"
        if fault == "touch-inhibited":
            fields[INPUT + "inhibited"] = "1"
        if fault == "touch-wrong":
            fields[INPUT + "name"] = "Another device"
        if fault == "missing-audio":
            del fields[PCM]
        if fault in ("four-idle", "active-front", "active-tele", "last-front",
                     "last-tele", "no-front-regs", "bad-front"):
            fields["/sys/bus/platform/devices/1c0a0000.csis/present"] = "1"
            fields["/sys/bus/platform/devices/1c060000.csis/present"] = "1"
            fields[TELE] = "streaming" if fault == "active-tele" else "not streaming"
            if fault != "no-front-regs":
                fields[FRONT] = {"active-front": "streaming", "bad-front": "not streaming\nactive"
                                 }.get(fault, "not streaming")
        if fault == "extra-debug":
            fields[FRONT] = "streaming"
        if fault == "no-uw":
            del fields["/sys/kernel/debug/1c050000.csis/regs"]
        if fault == "connected-bt":
            fields["/sys/class/bluetooth/hci0/hci0:42"] = ""
        if fault == "existing-alarm":
            fields[RTC] = "91919"
        if fault == "loaded":
            fields["/sys/module/zuma_sleep/present"] = ""
        if fault == "keep-helper":
            fields["/sys/module/drm_display_helper/present"] = ""
        if fault == "blocked":
            fields["/bt"] = "blocked"
            fields["/mix"] = "off"
        for name, data in fields.items():
            p = self.path(name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else (data + "\n").encode() if data else b"")
        serial = self.path("/sys/bus/serial/drivers/hci_uart_bcm/serial0-0")
        serial.parent.mkdir(parents=True)
        serial.symlink_to(self.path("/serial"))
        touch = self.path(TOUCH)
        touch.parent.mkdir(parents=True)
        if fault != "touch-unbound":
            touch.symlink_to(self.path("/touch"))
        for name in ("sleep-on-blank.sh", "deep-test.sh", "wifi.sh", "touch-guard.sh"):
            script = (LAB / name).read_text()
            # Only rebase absolute board paths. No hook or override in production scripts.
            script = re.sub(r"/(?:sys/|proc/(?:uptime|asound/|interrupts)|run/|var/lib/k1214|dev/(?:acd-debug|disk/))",
                            lambda m: root + m[0], script)
            self.executable(name, script)
        self.executable("aocsh.py", """#!/bin/bash
case "$*" in
    'audio dsp_state')
        if [[ $FAULT == phone-dsp ]]; then put "$root/phone" busy; fi
        printf 'DSP is IDLE\\n' ;;
    'ap_sleep_notify entering') event aoc-enter; put "$root/aoc" asleep; [[ $FAULT != aoc-fail ]] ;;
    'ap_sleep_notify exiting') event aoc-exit; put "$root/aoc" awake ;;
    *) exit 1 ;;
esac
""")
        if fault != "phone-missing":
            self.executable("phone_idle.py", """#!/bin/bash
event phone-check
if [[ $FAULT == phone-button && $(<"$root/panel") == off ]]; then put "$key_file" 11; fi
if [[ $FAULT == phone-malformed ]]; then printf 'invalid'; exit 0; fi
case $(<"$root/phone") in
    idle) printf '%064d\\n' 1 ;;
    changed) printf '%064d\\n' 2 ;;
    *) exit 1 ;;
esac
""")
        if fault == "nonexec":
            self.path(WORK + "wifi.sh").chmod(0o600)

    def path(self, absolute):
        return self.root / absolute.lstrip("/")

    def executable(self, name, script):
        p = self.path(WORK + name)
        p.write_text(script)
        p.chmod(0o700)

    def read(self, absolute):
        return self.path(absolute).read_text().strip()

    def run(self, args, direct=False):
        lock = self.path("/run/zuma-test.lock").open("a")
        try:
            if self.fault == "lock":
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            script = "deep-test.sh" if direct else "sleep-on-blank.sh"
            result = subprocess.run([self.path(WORK + script), *args],
                                    env=self.env, capture_output=True, text=True, timeout=10)
        finally:
            lock.close()
        self.events = self.read("/events").splitlines()
        return result


class Cp2Inputs(unittest.TestCase):
    """Use the same directories, links and IRQ files for Bash and Python."""

    def test_discovery(self):
        for fault in ("", "touch-shared", "touch-duplicate", "touch-missing", "touch-bad",
                      "touch-short", "touch-inhibited", "touch-wrong", "touch-unbound"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                b = Board(directory, "light", fault, initial=1)
                b.path("/sys/class/drm/card1-DSI-1/dpms").write_text("Off\n")
                work = b.path(WORK)
                source = (LAB / "cp2_core.py").read_text().replace("/sys/", directory + "/sys/")
                script = work / "cp2_core.py"
                script.write_text(source)
                # Load definitions only. No module, power state or service operations.
                guard = runpy.run_path(str(script))["BlankGuard"]
                shell = subprocess.run(["bash", "-c", "source ./touch-guard.sh && touch_init"],
                                       cwd=work, env=b.env, capture_output=True, timeout=3)
                self.assertEqual(shell.returncode == 0, not fault)
                if fault:
                    with self.assertRaises((RuntimeError, OSError)):
                        guard()
                    continue
                blank = guard()
                blank.check(rediscover=True)
                b.path("/sys/kernel/irq/118/per_cpu_count").write_text("1,0,0,0,0,0,0,0\n")
                blank.check()
                for path, value in ((KEY + "_active_count", "11"),
                                    (STATS, b.read(STATS).replace("frame_done 15", "frame_done 16")),
                                    (IRQ + "per_cpu_count", "98,0,0,0,0,0,0,0")):
                    old = b.read(path)
                    b.path(path).write_text(value + "\n")
                    with self.assertRaises(RuntimeError):
                        blank.check()
                    b.path(path).write_text(old + "\n")
                    blank.check()
                b.path(TOUCH).unlink()
                with self.assertRaises(RuntimeError):
                    blank.check()


class Blank(unittest.TestCase):
    cases = 0

    @classmethod
    def tearDownClass(cls):
        print(f"{cls.cases} simulated board scenarios", file=sys.stderr)

    def check_case(self, fault="", profile="light", result="reject", slept=False,
                   initial=0, args=("30", "down"), direct=False, **options):
        scenario = self.subTest(fault=fault, profile=profile, args=args, direct=direct, **options)
        with scenario, tempfile.TemporaryDirectory() as directory:
            b = Board(directory, profile, fault, initial=initial, **options)
            run = b.run(args, direct=direct)
            Blank.cases += 1
            debug = (run.returncode, run.stderr[-350:], b.events)
            expected = "state-freeze" if profile == "light" else "state-mem"
            self.assertEqual([s for s in b.events if s.startswith("state-")],
                             [expected] if slept else [], debug)
            if result == "reject":
                self.assertNotEqual(run.returncode, 0, debug)
            elif result != "cancel":
                self.assertEqual(run.returncode, result, debug)
            if slept:
                self.assertIn("accept-41", b.events, debug)
                self.assertLess(b.events.index("accept-41"), b.events.index(expected))
            if fault in ("reawake", "unmask", "framejump", "keyjump", "badkey", "low", "no-modem",
                         "nonexec", "lock", "touch-edge", "touch-grace", "touch-wrong",
                         "touch-inhibited", "touch-short", "touch-bad", "touch-shared",
                         "touch-missing", "touch-unbound", "touch-duplicate"):
                self.assertFalse(any(s.startswith("load-") for s in b.events), debug)
            if fault in ("touch-amps", "touch-driver", "touch-handoff", "touch-no-baseline"):
                self.assertNotIn("bt-block", b.events, debug)
            if fault in ("touch-edge", "touch-grace", "touch-amps", "touch-driver",
                         "touch-handoff", "touch-panel", "touch-sync", "touch-last",
                         "touch-commit", "touch-lit"):
                self.assertEqual(b.events.count("touch"), 1, debug)
            if fault == "touch-panel":
                self.assertIn("panel-on", b.events, debug)
                self.assertNotIn("wifi-off", b.events, debug)
            if fault == "touch-commit":
                self.assertIn("accept-41", b.events, debug)
            if profile == "offline":
                self.assertNotIn("phone-check", b.events, debug)
            elif fault.startswith("phone-"):
                if fault in ("phone-busy", "phone-grace", "phone-malformed", "phone-missing"):
                    self.assertFalse(any(s.startswith("load-") for s in b.events), debug)
                if fault in ("phone-busy", "phone-grace", "phone-handoff", "phone-no-baseline",
                             "phone-dsp", "phone-panel", "phone-button"):
                    self.assertNotIn("wifi-off", b.events, debug)
                if fault == "phone-panel":
                    self.assertIn("panel-on", b.events, debug)
                if fault in ("phone-sync", "phone-late", "phone-commit"):
                    self.assertIn("wifi-on", b.events, debug)
                    self.assertIn("alarm-clear", b.events, debug)
                if fault == "phone-commit":
                    self.assertIn("accept-41", b.events, debug)
            if fault.startswith("touch-"):
                self.assertNotIn("4294967295", run.stdout + run.stderr, debug)
            log = b.read(WORK + "sleep.log") if b.path(WORK + "sleep.log").exists() else ""
            self.assertNotIn("4294967295", log, debug)
            if slept and fault not in ("fail-suspend", "q-end"):
                self.assertIn("QH.QL delta=8192 interval=100.00..131.50 mean_mA=35.71", log, debug)
            else:
                self.assertNotIn("mean_mA=", log)
            self.assertNotIn("bt-uart-unbind", b.events, debug)
            self.assertNotIn("reboot", b.events)
            self.assertEqual(b.read(MODE), str(initial), debug)
            for key, val in {"/panel": "on", "/bt": "blocked" if fault == "blocked" else "unblocked",
                             "/mix": "off" if fault == "blocked" else "on",
                             "/sys/power/mem_sleep": "[s2idle]",
                             "/sys/power/pm_test": "[devices] none core" if fault == "last-pm" else "[none]",
                             "/sys/class/regulator/r1/state": "enabled",
                             "/sys/module/printk/parameters/console_suspend": "Y",
                             "/sys/module/s3c2410_wdt/parameters/keep_in_suspend": "N"}.items():
                self.assertEqual(b.read(key), val, (key, debug))
            self.assertTrue(b.path("/sys/class/bluetooth/hci0").is_dir(), debug)
            self.assertTrue(b.path("/sys/bus/serial/drivers/hci_uart_bcm/serial0-0").exists(), debug)
            self.assertEqual(b.events.count("aoc-enter"), b.events.count("aoc-exit"), debug)
            alarm = {"existing-alarm": "91919", "late-alarm": "99999",
                     "last-alarm": "99999", "arm-replaced": "99999"}.get(fault, "")
            self.assertEqual(b.read(RTC), alarm, debug)
            if "alarm-clear" in b.events:
                self.assertFalse(alarm, debug)
            for module in ("komodo_amps", "zuma_sleep", "km4_check", "komodo_meter", "drm_display_helper"):
                expected = (module == "zuma_sleep" and fault in ("loaded", "fail-unload")) or (
                    module == "drm_display_helper" and fault == "keep-helper")
                self.assertEqual(b.path("/sys/module/" + module).exists(), expected, (module, debug))
            if "unload-zuma_sleep" in b.events:
                self.assertIn("final-deadman-0", b.events)
            if options.get("dry") and "mode-core" in b.events:
                steps = [s for s in b.events if s.startswith("mode-")]
                self.assertEqual(steps, ["mode-core", "mode-deep", "mode-s2idle", "mode-none"], debug)

    def test_success(self):
        self.check_case(result=0, slept=True)

    def test_telephony(self):
        for fault in ("phone-busy", "phone-grace", "phone-missing", "phone-malformed",
                      "phone-handoff", "phone-no-baseline", "phone-dsp", "phone-panel", "phone-button",
                      "phone-sync", "phone-late", "phone-commit"):
            self.check_case(fault)
        self.check_case("phone-busy", profile="offline", result=0, slept=True)

    def test_touch_without_dpms_change(self):
        for profile in ("light", "offline"):
            for fault in ("touch-edge", "touch-grace", "touch-amps", "touch-driver"):
                self.check_case(fault, profile=profile, result=0)
            for fault in ("touch-handoff", "touch-panel", "touch-sync", "touch-last", "touch-commit"):
                self.check_case(fault, profile=profile, result=1)
            self.check_case("touch-lit", profile=profile, result=0, slept=True)
            self.check_case("touch-other", profile=profile, result=0, slept=True)

    def test_touch_unavailable(self):
        for fault in ("touch-missing", "touch-bad", "touch-short", "touch-duplicate",
                      "touch-shared", "touch-inhibited", "touch-unbound", "touch-wrong",
                      "touch-no-baseline", "touch-lost", "touch-rebound", "touch-blocked"):
            self.check_case(fault)

    def test_extra_receivers(self):
        self.check_case("four-idle", result=0, slept=True)
        for fault in ("active-front", "active-tele", "last-front", "last-tele",
                      "no-front-regs", "bad-front", "extra-debug", "no-uw"):
            self.check_case(fault)

    def test_profiles(self):
        self.check_case("keep-helper", result=0, slept=True, initial=1)
        self.check_case("blocked", result=0, slept=True)
        self.check_case(profile="offline", result=0, slept=True)
        self.check_case(profile="offline", result=0, slept=True, dry=True)
        self.check_case(profile="offline", result=0, slept=True, meter=True)

    def test_no_repeat(self):
        self.check_case("no-edge", result=75)
        for fault in ("reawake", "framejump", "keyjump", "unmask", "badkey", "low", "no-modem"):
            self.check_case(fault, result="cancel")
        self.check_case("lock", result=75)
        self.check_case("lock", result=75, direct=True, args=("30", "test", "keep", "light", "down"))

    def test_refusals(self):
        for fault in ("badslot", "fail-driver", "existing-alarm", "loaded", "connected-bt",
                      "missing-audio", "mixer-read", "aoc-fail", "nonexec"):
            self.check_case(fault)
        self.check_case(args=("30", "connected"), result=64)
        self.check_case(args=("30", "down", "bad"), result=64)
        self.check_case(profile="cp2", result=64)

    def test_cancel(self):
        for fault in ("term-amps", "term-driver", "term-panel", "term-alarm", "term-sync", "term-parent"):
            self.check_case(fault)
        self.check_case("term-meter", profile="offline", meter=True)
        self.check_case("term-mode", profile="offline", dry=True)

    def test_rollback(self):
        for fault in ("cp-lost", "fail-suspend", "fail-unload", "te-stuck", "q-end"):
            self.check_case(fault, slept=True)
        self.check_case("mif-down", profile="offline", dry=True, slept=True)
        self.check_case("malformed-stats", profile="offline", dry=True, slept=True)
        self.check_case("lost-route", profile="offline")

    def test_final_checks(self):
        for fault in ("late-screen", "late-cp", "late-alarm", "late-camera", "late-power",
                      "arm-replaced", "alarm-expired", "bad-rtc", "late-button", "count-malformed",
                      "last-screen", "last-frame", "last-audio", "last-alarm", "last-cp",
                      "last-key", "last-pm", "last-wlan", "last-usb", "last-bt",
                      "last-wake", "wake-refused"):
            self.check_case(fault)
        self.check_case("cpif-back", profile="offline")
        self.check_case("dry-lost", profile="offline", dry=True)


if __name__ == "__main__":
    unittest.main()
