#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Summarize completed, locked 60Hz paired trials by rate."""
from collections import defaultdict
import json
from pathlib import Path
import statistics
import sys

groups = defaultdict(list)
for name in sys.argv[1:]:
    rows = [json.loads(line) for line in Path(name).read_text().splitlines()
            if line.startswith("{")]
    phases = [r for r in rows if "phase" in r]
    assert rows[0]["locked"] and rows[0]["level"] == "1341"
    assert len(phases) == 4 and len(set(r["phase"] for r in phases)) == 1
    assert any(r.get("completed") == 4 for r in rows)
    assert any(r.get("restored") == "Off" and r["timeouts"] == 0 for r in rows)
    assert [r["mif"] for r in phases] in ([1014000,845000,845000,1014000],
                                         [845000,1014000,1014000,845000])
    for r in phases:
        assert 58 < r["scan"] < 63 and 14.9 < r["seconds"] < 15.3
        groups[r["phase"], r["mif"]].append(r)
for k, rows in sorted(groups.items()):
    def total(key):
        return sum(r[key] for r in rows)
    ma = total("ticks") * 2.5 * 3600 / 65536 / total("seconds")
    print(*k, f"{ma:.2f} mA {total('seconds'):.2f}s", "mean-p95",
          round(statistics.mean(r["p95"] for r in rows), 3),
          *(f"{s}={total(s)}" for s in ("renders", "late", "skipped", "gaps25", "late_flips", "cp_lock_ms")))
