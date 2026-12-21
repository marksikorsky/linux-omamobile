# SPDX-License-Identifier: GPL-2.0-only
"""Run the idle scheduler and chained real transaction code on a fake board."""
from contextlib import redirect_stdout
from pathlib import Path
import io
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_cp2_core as lab
sys.path.insert(0, str(lab.ROOT / "standby"))
import policy as p
import automatic as a
import cp2_core as c
import cp2_rtc as t


class Tests(unittest.TestCase):
    def test_usb_and_storage_before_changing_routes(self):
        values = {a.UFS/"gear":"HS_GEAR4", a.UFS/"lane":"2", a.UFS/"mode":"FAST_MODE",
                  a.UFS/"rate":"HS_RATE_B", "/proc/sys/kernel/tainted":"4612"}
        with patch.object(c, "one", return_value="configured") as usb, \
             patch.object(a, "read", side_effect=values.__getitem__) as reader:
            with self.assertRaisesRegex(RuntimeError, "USB still attached"):
                a.check_links()
            reader.assert_not_called()
            usb.return_value = "not attached"
            a.check_links()
            values[a.UFS/"lane"] = "1"
            with self.assertRaisesRegex(RuntimeError, "UFS mode"):
                a.check_links()
            values["/proc/sys/kernel/tainted"] = "128"
            with self.assertRaisesRegex(RuntimeError, "kernel oops"):
                a.check_links()

    def test_schedule(self):
        clock = p.Idle()
        def go(now, screen="Off", eligible=True, amount=0, mark=1):
            return clock.observe(now, screen, eligible, (amount,), mark)
        self.assertFalse(go(0))
        self.assertFalse(go(900))
        self.assertFalse(go(901, "On"))
        self.assertFalse(go(902))
        self.assertFalse(go(1021))
        self.assertTrue(go(1022))
        clock.resumed(1023, True)
        self.assertFalse(go(1047))
        self.assertTrue(go(1048))
        clock.resumed(1050, False)
        self.assertFalse(go(1500))
        self.assertFalse(go(1501, "On"))
        self.assertFalse(go(1502))
        self.assertFalse(go(1623, amount=100000))
        self.assertFalse(go(1637, amount=100050))
        self.assertTrue(go(1638, amount=100050))
        self.assertFalse(go(1639, eligible=False))
        self.assertFalse(go(1790))
        self.assertFalse(go(1911, mark=2))
        self.assertTrue(go(2031, mark=2))
        clock.postponed(2031)
        self.assertFalse(go(2090, mark=2))
        self.assertTrue(go(2091, mark=2))

    def test_timer(self):
        self.assertTrue(p.allow_next(0, 45, 44, True, True))
        for args in [(3,45,44,True,True), (0,45,44,False,True),
                     (1,45,45,True,False), (0,18,10,True,True), (0,60,60,True,True)]:
            self.assertFalse(p.allow_next(*args))

    def test_wake_evidence(self):
        stamp = "last: wake-up status 0x0 0x40000, EINT masks x"
        for irq, changed, trace, key, timer in [
                ("191", False, stamp, True, False), ("157", True, stamp, True, False),
                ("157", False, stamp, False, True), ("158", False, stamp, False, True),
                ("", False, stamp, False, False), ("85", False, stamp, False, False),
                ("157", False, "other wake", False, False)]:
            u = SimpleNamespace(mark=lambda: [0,0], stats=lambda: {})
            with patch.object(a, "irq_id", side_effect=["191","158","157"]), \
                 patch.object(a, "power_count", side_effect=[(0,), (int(changed),)]), \
                 patch.object(a, "read", side_effect=[irq,trace]), \
                 patch.object(t, "uptime", return_value=45), patch.object(t.Trial, "finish"):
                obj = a.Standby(u)
                obj.t0 = 0
                obj.finish()
                self.assertEqual((obj.key, obj.timer), (key,timer))

    def test_key_requests_locked_wake_only(self):
        for key, lit, locked in ((True,False,True), (True,True,True), (True,False,False),
                                 (False,False,True)):
            user = SimpleNamespace(DRM="panel", locked=lambda: locked)
            obj = SimpleNamespace(u=user, key=key, timer=not key, dt=44.7, seconds=45,
                                  idle=lambda: False, samples=0, limit=4)
            with patch.object(a, "storage"), patch.object(a, "user_command") as cli, \
                 patch.object(a, "read", return_value="On" if lit else "Off"), \
                 redirect_stdout(io.StringIO()):
                self.assertFalse(a.Standby.checkpoint(obj, 0, None))
                if key and not lit and locked:
                    cli.assert_called_once_with(user, "omamobile-keys", "wake")
                else:
                    cli.assert_not_called()

    def test_bluetooth_registered(self):
        state = t.Trial()
        for enabled, bound, present, connected in ((False, True, True, False),
                (True, True, True, False), (False, False, True, False),
                (False, True, False, False), (False, True, True, True)):
            fs = SimpleNamespace(islink=lambda _: bound, isdir=lambda _: present)
            with patch.object(c, "os", SimpleNamespace(path=fs)), \
                 patch.object(c, "glob", SimpleNamespace(glob=lambda _: [1] if connected else [])), \
                 patch.object(c, "bluetooth", return_value="unblocked" if enabled else "blocked"), \
                 patch.object(c, "write") as writer:
                if bound and present and not enabled and not connected:
                    state.bluetooth_off()
                else:
                    with self.assertRaises(RuntimeError):
                        state.bluetooth_off()
                writer.assert_not_called()

    def test_latch(self):
        with tempfile.TemporaryDirectory() as d, patch.object(a, "PENDING", Path(d)/"test"):
            a.arm()
            self.assertTrue(a.PENDING.exists())
            with self.assertRaises(FileExistsError):
                a.arm()
            a.disarm()
            self.assertFalse(a.PENDING.exists())

    def test_storage_messages(self):
        import re
        base = "PM: suspend entry (deep)\nPM: suspend exit"
        for event in ("ufs phy: lane 0 calibration timed out", "lane 1 calibration timed out",
                      "no calibration after the sleep, left for the link start-up",
                      "ufs phy calibration failed", "ufshcd: saved_err 0x00020000",
                      "13200000.ufs: host reset failed", "I/O error, dev sda",
                      "EXT4-fs error (device sda)", "Buffer I/O error on dev sda",
                      "EXT4-fs warning", "Aborting journal on device",
                      "Remounting filesystem read-only", "ufs-exynos: fatal error"):
            with self.subTest(event=event), patch.object(c, "run", return_value=base+"\n"+event) as run:
                with self.assertRaisesRegex(RuntimeError, "storage error"):
                    c.suspend_messages(1234)
                expr = run.call_args[0][-1].split("=", 1)[1]
                self.assertRegex(event, expr)
                for good in ("ufshcd: saved_err 0x0000", "13200000.ufs: link active"):
                    self.assertIsNone(re.search(expr, good))
        with patch.object(c, "run", return_value=base):
            self.assertEqual(c.suspend_messages(1234), base)

    def test_online_between_attempts(self):
        import inspect
        self.assertEqual(inspect.signature(a.attempt).parameters['intervals'].default, 1)
        clock = p.Idle()
        clock.resumed(1000, True)
        self.assertFalse(clock.observe(1001, "Off", True, (1, 2), 1))
        self.assertFalse(clock.observe(1024, "Off", True, (1, 2), 1))

    def test_chained(self):
        for case, count, fail in (("ok",4,False), ("wake",1,False), ("touch",1,True),
                                  ("new_alarm",1,True), ("busy",1,True), ("storage",1,True),
                                  ("phone",1,True), ("occasional",2,True),
                                  ("calibration_abort",1,True), ("late_io_error",2,True)):
            with self.subTest(case=case):
                b = lab.Board()
                b.rtc = t.Trial(45)
                b.fs.update({c.PARAM + k: v for k, v in b.rtc.params.items()})
                b.fs.update({t.WDT:"N", t.CONSOLE:"Y", t.RTC+"since_epoch":"1000",
                             "/proc/uptime":"100.00 0"})
                b.result = 0
                b.journal = "PM: suspend entry (deep)\nPM: suspend exit"
                b.after = (lab.AFTER.replace("slept 0, stayed up 1", "slept 1, stayed up 0")
                           .replace("4 -> 4", "4 -> 5").replace("31 -> 31", "31 -> 33")
                           .replace("count 4, memory down count 31", "count 5, memory down count 33")
                           .replace("guard 1", "guard 2").replace("lost 0x0", "lost 0xf")
                           .replace("0x7a80 -> 0x7a80", "0x0 -> 0xfff3"))
                if case == "calibration_abort":
                    b.journal += "\nufs phy: lane 0 calibration timed out"
                seen = []
                def checkpoint(pos, blank):
                    self.assertFalse(b.wifi or b.notify or "zuma_sleep" in b.loaded)
                    self.assertTrue(b.bt_attached and b.bt == "blocked")
                    self.assertTrue(b.awake)
                    seen.append(pos)
                    b.fs[lab.STATUS] = lab.BEFORE
                    b.fs[t.RTC + "since_epoch"] = "1000"
                    b.fs["/proc/uptime"] = "100.00 0"
                    if case == "late_io_error":
                        b.journal += "\nI/O error, dev sda"
                    if case == "touch": b.activity("touch")
                    if case == "new_alarm": b.fs[t.ALARM] = "9000"
                    if case == "busy": b.fs[lab.PCM] = "running"
                    if case == "phone": b.phone = None
                    if case == "storage" or (case == "occasional" and pos == 1):
                        raise RuntimeError("UFS")
                    return case != "wake"
                b.rtc.checkpoint = checkpoint
                b.rtc.returned = lambda: self.assertTrue(b.wifi and b.bt_attached)
                with patch.object(c, "MANAGED_DISPLAY", True), patch.object(c, "power_ready", lambda: True), redirect_stdout(io.StringIO()):
                    lab.Transaction().execute(b, count=count, fail=fail)
                aborted = case in ("calibration_abort", "late_io_error")
                self.assertEqual(seen, list(range(count - int(aborted))))
                if aborted:
                    self.assertTrue(b.wifi and b.bt_attached)
                if case == "new_alarm": self.assertEqual(b.fs[t.ALARM], "9000")
                self.assertEqual(b.calls.count(("./wifi.sh","off")), 1)
                self.assertFalse(any(k in (t.BT + "bind", t.BT + "unbind") for k,v in b.writes))
                self.assertEqual(b.calls.count(("rmmod","zuma_sleep")), count)


if __name__ == "__main__":
    unittest.main()
