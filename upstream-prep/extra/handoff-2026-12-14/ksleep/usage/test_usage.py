"""Offline invariant checks for the usage experiment."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import report
import reports
import sensor

class Checks(unittest.TestCase):
    def test_reporting_hint_requires_follow(self):
        with patch.object(reports,"request",return_value={"screen_on":False,"following":False}):
            with self.assertRaisesRegex(RuntimeError,"unexpected modem"):
                reports.hint(False,20)

    def test_no_wireless_test_on_cellular(self):
        with patch.object(Path,"read_text",return_value="up\n"), \
             patch.object(reports.subprocess,"check_output",return_value="1.1.1.1 dev rmnet0 src 192.0.2.5"):
            with self.assertRaisesRegex(RuntimeError,"not primary"):
                reports.check_wifi()

    def test_restore_modem_for_actual_panel(self):
        for panel in ("On","Off"):
            with patch.object(Path,"read_text",return_value=panel+"\n"), \
                 patch.object(reports,"request",return_value={"screen_on":panel=="On"}) as call:
                reports.restore()
                call.assert_called_once_with(dict(action="screen-state",on=panel=="On",hold=1))

    def test_other_worker(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            for other in ("com.google.usf","com.google.chre.non_wake_up","Hyprland"):
                (p/"comm").write_text(other+"\n")
                with self.assertRaisesRegex(RuntimeError,"wrong consumer"):
                    sensor.identify(p)

    def test_reject_recycled_pid(self):
        with patch.object(sensor,"identify",return_value=[111,445]):
            with self.assertRaisesRegex(RuntimeError,"restarted"):
                sensor.current([111,444])

    def test_foreign_hint(self):
        with patch.object(sensor,"current",return_value=(640,600)), patch.object(sensor.subprocess,"run") as call:
            with self.assertRaisesRegex(RuntimeError,"foreign"):
                sensor.change([101,1],sensor.ECO)
            call.assert_not_called()

    def test_stalled(self):
        with self.assertRaisesRegex(RuntimeError,"stalled"):
            sensor.delta((128,10,5,10,100),(128,10,8,20,200))

    def test_deltas(self):
        self.assertEqual(sensor.delta((128,10,5,10,100),(128,35,12,20,200)),
                         dict(sensor_min=128,sensor_wakes=25,trans7=7,max7_pct=10))

    def test_weighted(self):
        self.assertAlmostEqual(report.avg([dict(ticks=65536,seconds=10),
                                           dict(ticks=65536,seconds=20)]),600)

    def test_incomplete(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"trial"
            p.write_text(json.dumps({"initial":"Off"})+"\n")
            with self.assertRaises(ValueError):
                list(report.rows(p))

    def test_idle_display_requires_motion_and_restore(self):
        entries=[dict(initial="Off",miss=0,rates=[2028000],locked=True,level="1341"),
                 dict(ready="buffer"),dict(phase="scroll",mif=2028000,cycle=0,ticks=49000,
                 adaptive="installed",scanout_test=True,scan=60),dict(completed=1),
                 dict(service_ok=True),dict(idle_scanout="0"),dict(restored="Off",timeouts=0)]
        with TemporaryDirectory() as d:
            p=Path(d)/"trial"
            def trial():
                p.write_text("\n".join(map(json.dumps,entries)))
                return list(report.rows(p))
            self.assertEqual(len(trial()),1)
            entries[2]["scan"]=0
            with self.assertRaisesRegex(ValueError,"transfers"): trial()
            entries[2]["phase"]="read"
            self.assertEqual(len(trial()),1)
            entries.pop(5)
            with self.assertRaisesRegex(ValueError,"restoration"): trial()
            entries[2]["observe_panel"]=True
            with self.assertRaisesRegex(ValueError,"service unverified"): trial()
            entries.insert(5,dict(panel_service_ok=True))
            self.assertEqual(len(trial()),1)

    def test_unmatched_panel_series(self):
        with self.assertRaisesRegex(ValueError,"expected matching"):
            with patch.object(report,"rows",side_effect=[
                    [(("1341",True,"buffer"),dict(scanout_test=True,mif=2028000))],
                    [(("1341",True,"buffer"),dict(scanout_test=False,mif=2028000))]]):
                report.report(["a","b"])

    def test_meter_after_restoration(self):
        entries=[dict(initial="Off",miss=0,rates=[676000],locked=True,level="1341"),
                 dict(ready="buffer"),dict(phase="read",mif=676000,cycle=0,ticks=49000,
                 meters="awake",c2="4567"),dict(completed=1),dict(c2_restored=True),
                 dict(restored="Off",timeouts=0),dict(meter_released=True)]
        with TemporaryDirectory() as d:
            p=Path(d)/"trial"
            p.write_text("\n".join(map(json.dumps,entries)))
            self.assertEqual(len(list(report.rows(p))),1)
            for i in (3,4,5,6):
                p.write_text("\n".join(map(json.dumps,entries[:i]+entries[i+1:])))
                with self.assertRaises(ValueError): list(report.rows(p))

if __name__=="__main__":
    unittest.main()
