#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Audit each true sleep independently, including partial trials."""
import argparse
from pathlib import Path
import re


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def audit(names, verbose=False):
    rows, incomplete = [], []
    for name in names:
        log = name.read_text()
        test = re.split(r"(?m)^Start (\w+) (\d+)$", log)
        for i in range(1, len(test), 3):
            command, index, body = test[i:i+3]
            if command == "core":
                continue
            tag = f"{name.name}#{index}"
            if not re.search(rf"(?m)^Passed {command} {index}$", body):
                incomplete.append((tag, next((s for s in body.splitlines()
                                             if s.startswith("Stopped:")), "no final confirmation")))
                continue
            check(body.count("CP2 sample ") == 1, tag)
            match = re.search(r"CP2 sample RTC=\d+s interval=([\d.]+)s ticks=(\d+) mean_mA=([\d.]+)", body)
            check(match, tag)
            seconds, ticks, printed = match.groups()
            seconds, ticks = float(seconds), int(ticks)
            check(seconds > 0 and ticks > 0, tag)
            ma = ticks * 9000 / 65536 / seconds
            check(abs(ma - float(printed)) < .015, tag)
            check(all(s in body for s in ("suspends 1, the SoC slept 1, stayed up 0",
                  "restored interfaces: 0x1fff", "cp2-core: guard 2 smc errors 0",
                  "CP2 RTC test passed. CP online.", "Mobile route restored",
                  "Restored Wi-Fi, default route and power settings")), tag)
            before, after, ram0, ram1 = map(int, re.search(
                r"last: SoC down count (\d+) -> (\d+), memory down count (\d+) -> (\d+)", body).groups())
            check(after == before + 1 and ram1 > ram0 and after not in [r[0] for r in rows], tag)
            counters = tuple(map(int, re.search(
                r"Verified frame_count, frame_done, TE (\d+) (\d+) (\d+) blank=ok", body).groups()))
            check(min(counters) >= 50, tag)
            rows.append((after, seconds, ticks, ma, counters[1]))
            if verbose:
                print(f"{tag} SoC={after} {seconds:.2f}s {ma:.2f}mA frames={counters[1]}")
    if rows:
        _, times, ticks, ma, frames = zip(*rows)
        print(f"{len(rows)} fully verified. Deep {sum(times):.2f}s, {sum(ticks)*9000/65536/sum(times):.2f}mA "
              f"({min(ma):.2f}..{max(ma):.2f}). frame_done {min(frames)}..{max(frames)}.")
    for row in incomplete:
        print("Excluded", *row)
    return len(rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("logs", nargs="+", type=Path)
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--minimum", type=int, default=0)
    args = p.parse_args()
    check(audit(args.logs, args.verbose) >= args.minimum, "not enough complete trials")
