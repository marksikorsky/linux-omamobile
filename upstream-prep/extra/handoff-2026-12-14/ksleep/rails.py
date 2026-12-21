#!/usr/bin/env python3
"""Decode komodo_rails snapshots against the local vendor tree and stock DTBO."""
import argparse
import csv
import re
import sys
from pathlib import Path


def read_snapshot(lines):
    data = {}
    for line in lines:
        if not line.strip():
            continue
        chan, kind, start, raw = line.split()
        for offset, val in enumerate(bytes.fromhex(raw), int(start, 16)):
            key = int(chan), int(kind, 16), offset
            if key in data:
                raise ValueError(f"duplicate register {key}")
            data[key] = val
    return data


def fields(root, chip):
    path = root / f"include/linux/mfd/samsung/s2mpg{chip}-register.h"
    addresses = dict(re.findall(rf"S2MPG{chip}_PM_(\w+)\s*=\s*(0x\w+)", path.read_text()))
    src = (root / f"drivers/regulator/s2mpg{chip}-regulator.c").read_text()
    pattern = r'REG_DESC\("(\w+)",[^\n]*\n\s*_REG\(_(\w+)\),\s*_MASK\(_([0-7_]+)\)'
    for name, reg, bits in re.findall(pattern, src):
        mask = sum(1 << int(b) for b in bits.split("_"))
        yield name, int(addresses[reg], 16), mask


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    work = Path.home() / "komodo-work"
    parser.add_argument("--tree", type=Path, default=work / "downloads/google-gs/gs")
    parser.add_argument("--dt", type=Path, default=work / "stockdt/dtbo.34.dts")
    args = parser.parse_args()
    dt = args.dt.read_text()
    nodes = dict(re.findall(r"\b((?:LDO|BUCK)\w+)\s*\{([^{}]*)\};", dt))
    sources = re.findall(r"sel_vgpio\s*=\s*<([^>]+)>", dt)
    data = read_snapshot(sys.stdin)
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(["rail", "schematic", "addr", "mask", "live", "dt_mode", "always_on", "status"])
    for chan, chip in enumerate([14, 15]):
        start = (0x97, 0xa6)[chan]
        want = bytes(int(s, 0) for s in sources[chan].split())
        if len(want) != (11, 10)[chan]:
            raise ValueError("wrong PCTRLSEL length")
        have = bytes(data[chan, 1, start+i] for i in range(len(want)))
        print(f"S2MPG{chip} PCTRLSEL {have.hex()} (DT {want.hex()}) "
              f"meter enabled={bool(data[chan, 10, 8] & 1)}", file=sys.stderr)
        rails = list(fields(args.tree, chip))
        if len(set(r[0] for r in rails)) != (34, 45)[chan]:
            raise ValueError(f"unexpected descriptor count {chip}: {len(rails)}")
        for name, addr, mask in rails:
            node = nodes[name]
            label = re.search(r'schematic-name\s*=\s*"([^"]+)"', node)
            mode = re.search(r"regulator-initial-mode\s*=\s*<(0x\w+)>", node)
            shift = (mask & -mask).bit_length() - 1
            live = (data[chan, 1, addr] & mask) >> shift
            dt_mode = int(mode[1], 0) if mode else None
            active = "regulator-always-on" in node
            if dt_mode is None:
                status = "unknown"
            elif not live and not active:
                status = "off"
            elif live == (dt_mode & (mask >> shift)):
                status = "match"
            else:
                status = "inspect"
            out.writerow([name, label[1] if label else "", hex(addr), hex(mask),
                          live, dt_mode, int(active), status])


if __name__ == "__main__":
    main()
