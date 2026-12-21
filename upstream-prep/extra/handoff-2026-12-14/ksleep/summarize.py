#!/usr/bin/env python3
"""Pivot Komodo meter readings by rail, without adding upstream and downstream power."""
import csv
import sys
from pathlib import Path
from meter import decode

paths = [Path(p) for p in sys.argv[1:]]
if not paths:
    raise SystemExit("Pass raw meter files in report order")
out = csv.writer(sys.stdout, lineterminator="\n")
out.writerow(["rail", "name"] + [p.stem + "_mW" for p in paths])
columns = []
names = {}
for path in paths:
    records = [decode(s) for s in path.read_text().splitlines() if s.strip()]
    if not records or [r[0] for r in records] != [14, 15] * (len(records) // 2):
        raise ValueError(f"{path}: expected pairs of PMIC samples")
    ticks = {}
    weighted = {}
    for chip, n, channels in records:
        for rail, (name, mw, disabled) in channels.items():
            if disabled and path.stem != "awake":
                raise ValueError(f"{path}: {rail} is excluded in sleep")
            # BB_HLDO alone exceeds battery input in both external sleep runs.
            # Keep raw counters for calibration and exclude this channel here.
            if rail == "BUCKBOOST":
                continue
            names[rail] = name
            ticks[rail] = ticks.get(rail, 0) + n
            weighted[rail] = weighted.get(rail, 0) + n * mw
    columns.append({rail: str(round(weighted[rail] / ticks[rail], 3)) for rail in ticks})
for rail in names:
    out.writerow([rail, names[rail]] + [c.get(rail, "") for c in columns])
