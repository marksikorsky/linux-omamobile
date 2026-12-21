"""Check the MAX77779 sign, scaling, time base and wraparound from saved readings."""
import unittest
from charge_rate import net


class ChargeRate(unittest.TestCase):
    def test_measured(self):
        ma, watts = net((171.98, 26328117, 3876640), (346.99, 27917899, 3888281))
        self.assertAlmostEqual(ma, 1247.5, places=1)
        self.assertAlmostEqual(watts, 4.84, places=2)

    def test_wrap_both_ways(self):
        low, high = 32768, 2**32 - 32768
        for start, end, sign in [(high, low, 1), (low, high, -1)]:
            with self.subTest(sign=sign):
                self.assertEqual(net((0, start, 3800000), (9, end, 3900000)),
                                 (sign * 1000, sign * 3.85))

    def test_clock(self):
        for t in (1, 0):
            with self.assertRaises(ValueError):
                net((1, 0, 3800000), (t, 100, 3800000))
