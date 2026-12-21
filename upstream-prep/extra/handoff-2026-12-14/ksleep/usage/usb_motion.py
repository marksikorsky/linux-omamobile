#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Paired USB timings and direct PMIC rail readings, no battery extrapolation."""
from collections import defaultdict
from pathlib import Path
import json
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from meter import decode

A, B = 1014000, 845000
RAILS = ("S1M_VDD_MIF", "S4S_VDD2H_MEM", "S5S_VDDQ_MEM", "S2S_VDD_G3D",
         "S5M_VDD_INT", "S4M_VDD_CPUCL0", "S2M_VDD_CPUCL1", "S3M_VDD_CPUCL2")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def samples(path):
    log = path.read_text()
    rows = [json.loads(line) for line in log.splitlines() if line.startswith("{")]
    check(len(rows) >= 9 and "Deactivated successfully" in log and
          rows[0].get("power_source") == "USB" and rows[0]["locked"] and
          rows[0]["level"] == "1341" and rows[0]["initial"] == "Off" and rows[0]["miss"] == 0
          and rows[1] == dict(ready="buffer", gpu="G715"), "metadata")
    check(rows[-3:] == [dict(completed=4), dict(restored="Off", mif=421000, timeouts=0),
                        dict(meter_released=True)], "restore or release")
    rates = rows[0]["rates"]
    check(rates in ([A,B,B,A], [B,A,A,B]), "unpaired")
    data = rows[2:-3]
    check(len(data) == 4 and data[0]["phase"] in ("scroll","open"), "missing phase")
    for i,r in enumerate(data):
        check(r["power_source"] == "USB" and not r.keys() & {"mA","watts","ticks"},
              "battery and USB mixed")
        check(r["mif"] == rates[i] and r["meters"] == "awake" and
              r["cycle"] == i and r["phase"] == data[0]["phase"] and
              r["temp"] < 390 and 14.94 < r["seconds"] < 15.45 and 58 <= r["scan"] <= 62 and
              r["renders"] + r["skipped"] == 900, "inconsistent motion trial")
        rails, chips = {}, set()
        for raw in r["raw"]:
            chip, count, table = decode(raw)
            check(abs(count/62.5-r["seconds"]) < .35, "meter interval")
            chips.add(chip)
            rails.update({name:mw for name,mw,_ in table.values()})
        check(chips == {14,15} and set(RAILS)<=rails.keys(), "missing PMIC channel")
        r["rails"] = rails
    return data


def summarize(paths):
    groups = defaultdict(list)
    for path in paths:
        for r in samples(path):
            groups[r["phase"], r["mif"]].append(r)
    for key, rows in sorted(groups.items()):
        n = sum(r["seconds"] for r in rows)
        print(*key, f"{n:.2f}s", *(f"{k}={sum(r[k] for r in rows)}"
              for k in ("renders","late","skipped","gaps25","late_flips")),
              "mean p95/p99 ms", *(round(statistics.mean(r[k] for r in rows),3)
                                     for k in ("p95","p99")), "peak first ms",
              max(r["first_ms"] for r in rows))
        print("mW", *(f"{k}={sum(r['rails'][k]*r['seconds'] for r in rows)/n:.1f}"
                      for k in RAILS))


if __name__ == "__main__":
    summarize([Path(p) for p in sys.argv[1:]])
