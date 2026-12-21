"""Guard against accidental battery estimates or false timing claims on USB."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import report
import usb_motion as m


class Usb(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "sample"
        rates = [m.A,m.B,m.B,m.A]
        self.rows = [dict(initial="Off", level="1341", locked=True, miss=0, rates=rates,
                          power_source="USB"), dict(ready="buffer", gpu="G715")]
        for i,rate in enumerate(rates):
            self.rows.append(dict(power_source="USB", phase="scroll", cycle=i,
                             mif=rate, meters="awake", renders=900, skipped=0,
                             scan=60, seconds=15, temp=370, raw=["14","15"]))
        self.rows += [dict(completed=4), dict(restored="Off", mif=421000, timeouts=0),
                      dict(meter_released=True)]
        mock = patch.object(m, "decode", lambda s: (int(s),938,
            {k:(k,5,False) for k in m.RAILS}))
        mock.start()
        self.addCleanup(mock.stop)

    def save(self):
        self.path.write_text("\n".join(map(json.dumps, self.rows)) + "\nDeactivated successfully.\n")

    def test_battery_rejects_rail_only_measurement(self):
        self.save()
        self.assertEqual(len(m.samples(self.path)), 4)
        with self.assertRaisesRegex(ValueError, "USB rail"):
            list(report.rows(self.path))

    def test_corrupted_trial(self):
        for k, v in (("renders", 899), ("seconds", 8), ("raw", ["14"]),
                     ("cycle", 3), ("mA", 380), ("scan", 35), ("temp", 410)):
            with self.subTest(k=k), patch.dict(self.rows[2], {k:v}):
                self.save()
                with self.assertRaises(ValueError):
                    m.samples(self.path)

    def test_restore_failed(self):
        self.rows[-2]["restored"] = "On"
        self.save()
        with self.assertRaises(ValueError):
            m.samples(self.path)


if __name__ == "__main__":
    unittest.main()
