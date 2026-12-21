# SPDX-License-Identifier: GPL-2.0-only
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pstore_summary import summarize, records

START = "[ 1.000000] PM: suspend entry (s2idle)\n"
END = "[ 2.000000] PM: suspend exit\n"
PMIC = "[ 1.300000] exynos-acpm-protocol Timeout! ch:2 s:47 bitmap:400000000000.\n"
ERR = "[ 1.300050] sec-pmic-acpm pmic-1: Failed to sync masks in 5\n"
RX = "[ 1.800000] exynos-acpm-protocol RX front can not keep up with TX front.\n"
SMC = "[ 1.005000] tensor_sec_reg_write(): SMC failed: -22 (register 0x3a88)\n"


class Pstore(unittest.TestCase):
    def test_separate_cycles_and_redaction(self):
        secret = "sentinel_should_never_escape"
        rows = summarize(PMIC + START + SMC + END + START + secret + "\n" + PMIC + ERR + RX)
        self.assertEqual(len(rows), 2)
        self.assertNotIn(secret, json.dumps(rows))
        self.assertTrue(rows[0]["exit_seen"])
        self.assertEqual(rows[0]["eint3_einval"], 1)
        self.assertFalse(rows[1]["exit_seen"])
        self.assertEqual(rows[1]["first_ms"], {"pmic": 300, "rx_front": 800})
        self.assertEqual(rows[1]["pmic"], [dict(delta_us=0, seq=47, occupied=1,
                         own_bit=True, next_error="mask_5", gap_us=50)])
        self.assertEqual(rows[1]["rx_front_stalls"], 1)
        self.assertEqual(rows[1]["tx_full"], 0)

    def test_no_spurious_pairing(self):
        for tail in (ERR.replace("300050", "302000"), RX + ERR, END + ERR,
                     ERR.replace("pmic-1", "other"), PMIC.replace("ch:2", "ch:9") + ERR):
            self.assertNotIn("next_error", summarize(START + PMIC + tail)[0]["pmic"][0])

    def test_other_sleep_and_invalid_packets(self):
        self.assertEqual(summarize(START.replace("s2idle", "deep") + PMIC + END), [])
        self.assertFalse(summarize(START + PMIC.replace("s:47", "s:64"))[0]["pmic"])
        self.assertFalse(summarize(START + PMIC.replace("s:47", "s:0"))[0]["pmic"])
        self.assertFalse(summarize(START + PMIC.replace("s:47", "s:1"))[0]["pmic"][0]["own_bit"])

    def test_journal_binary_and_text(self):
        data = START + PMIC + END
        out = b"\n".join(json.dumps({"FILE": x}).encode() for x in [data, list(data.encode())])
        with patch("pstore_summary.subprocess.run", return_value=SimpleNamespace(stdout=out)):
            self.assertEqual(list(records("-5")), summarize(data) * 2)
            with self.assertRaises(ValueError):
                list(records("--help"))


if __name__ == "__main__":
    unittest.main()
