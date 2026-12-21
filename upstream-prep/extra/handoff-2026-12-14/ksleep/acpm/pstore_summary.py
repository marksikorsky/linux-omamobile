#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read one boot's systemd-pstore FILE records locally. Emit numeric sleep diagnostics only."""
from collections import Counter
import json
import re
import subprocess
import sys

STAMP = re.compile(r"\[\s*(\d{1,9})\.(\d{6})\]")
TIMEOUT = re.compile(r"Timeout! ch:(\d{1,2}) s:(\d{1,2}) bitmap:([0-9a-f]{1,16})\.")
MASK = re.compile(r"Failed to sync masks in ([5-9])\b")
CHANNELS = {0: "dvfs", 2: "pmic", 9: "thermal"}


def summarize(log):
    cycles = []
    cycle = None
    for line in log.splitlines():
        stamp = STAMP.search(line)
        if not stamp:
            continue
        us = int(stamp[1]) * 1_000_000 + int(stamp[2])
        if "PM: suspend entry (" in line:
            cycle = None
            if "PM: suspend entry (s2idle)" in line:
                start = us
                cycle = dict(exit_seen=False, eint3_einval=0, response_timeouts=Counter(),
                             rx_front_stalls=0, tx_full=0, irq_read_errors=0, mask_errors=[],
                             first_ms={}, pmic=[])
                cycles.append(cycle)
                pending = None
                first = None
            continue
        if cycle is None or us < start:
            continue
        ms = (us - start) // 1000
        if "PM: suspend exit" in line:
            cycle.update(exit_seen=True, duration_ms=ms)
            cycle = None
            continue
        if "tensor_sec_reg_write(): SMC failed: -22 (register 0x3a88)" in line:
            cycle["eint3_einval"] += 1
        if "exynos-acpm-protocol" in line:
            if m := TIMEOUT.search(line):
                channel, seq, bitmap = int(m[1]), int(m[2]), int(m[3], 16)
                if channel not in CHANNELS or not 1 <= seq <= 63:
                    pending = None
                    continue
                label = CHANNELS[channel]
                cycle["response_timeouts"][label] += 1
                cycle["first_ms"].setdefault(label, ms)
                pending = None
                if channel == 2 and len(cycle["pmic"]) < 8:
                    if first is None:
                        first = us
                    event = dict(delta_us=us - first, seq=seq, occupied=bitmap.bit_count(),
                                 own_bit=bool(bitmap & (1 << (seq - 1))))
                    cycle["pmic"].append(event)
                    pending = (us, event)
            elif "RX front can not keep up with TX front" in line:
                # This printk has no channel ID. Never label it as channel 2.
                pending = None
                cycle["rx_front_stalls"] += 1
                cycle["first_ms"].setdefault("rx_front", ms)
            elif "TX queue is full" in line:
                pending = None
                cycle["tx_full"] += 1
        if "pmic-1" not in line:
            continue
        if m := MASK.search(line):
            name = "mask_" + m[1]
            cycle["mask_errors"].append(int(m[1]))
        elif "Failed to read IRQ status" in line:
            name = "irq_read"
            cycle["irq_read_errors"] += 1
        else:
            continue
        if pending is not None and 0 <= us - pending[0] <= 1000:
            # Temporal proximity only. The kernel log does not carry request IDs here.
            pending[1].update(next_error=name, gap_us=us - pending[0])
        pending = None
    return cycles


def records(boot):
    if not re.fullmatch(r"0|-[1-9][0-9]?", boot):
        raise ValueError("expected a relative boot number")
    proc = subprocess.run(["journalctl", "-q", "-b", boot, "-o", "json", "-a",
                           "--output-fields=FILE", "SYSLOG_IDENTIFIER=systemd-pstore",
                           "--no-pager"], capture_output=True, check=True)
    for row in proc.stdout.splitlines():
        data = json.loads(row).get("FILE")
        if isinstance(data, list):
            data = bytes(data).decode("utf-8", "replace")
        if isinstance(data, str):
            yield from summarize(data)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: pstore_summary.py BOOT")
    try:
        result = list(records(sys.argv[1]))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        sys.exit("Unable to read pstore records")
    if not result:
        sys.exit("No s2idle records in this boot's pstore")
    print(json.dumps(result, indent=2))
