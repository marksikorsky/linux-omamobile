#!/usr/bin/env python3
"""Convert raw, interval-specific S2MPG14/15 samples into average rail mW."""
import re
import sys
from pathlib import Path

BASE = Path.home() / "komodo-work"
TREE = BASE / "downloads/google-gs/gs"
DT = BASE / "stockdt/dtbo.34.dts"


def scales(chip):
    header = (TREE / "include/linux/mfd/samsung/s2mpg1415-register.h").read_text()
    factors = dict(re.findall(r"#define (\w+POWER\w*)\s+_IQ30\(u32,\s*([.0-9]+)\)", header))
    enums = dict(re.findall(r"\b((?:LDO|BUCK)\w+)\s*=\s*(0x[0-9A-Fa-f]+)", header))
    src = (TREE / f"drivers/regulator/s2mpg{chip}-powermeter.c").read_text()
    src = src.split(f"u32 s2mpg{chip}_muxsel_to_power_resolution(", 1)[1].split("default:", 1)[0]
    nodes = dict(re.findall(r"\b((?:LDO|BUCK)\w+)\s*\{([^{}]*)\};", DT.read_text()))
    result = {}
    for labels, factor in re.findall(r"((?:\s*case \w+:)+)\s*return (\w+);", src):
        for label in re.findall(r"case ((?:BUCK|LDO)\w+):", labels):
            name = label
            if label[-1].isnumeric():
                name += "M" if chip == 14 else "S"
            info = nodes[name]
            desc = re.search(r'schematic-name\s*=\s*"([^"]+)"', info)
            result[int(enums[label], 0)] = (name, desc[1] if desc else name,
                                            float(factors[factor]), "odpm_disable_in_sleep" in info)
    # ODPM uses the per-channel shunt value from the board overlay.
    shunts = dict(re.findall(r"\b(VSEN_C[1-6])\s*\{([^{}]*)\};", DT.read_text()))
    for index in range(3):
        name = f"VSEN_C{1 + index + (chip - 14) * 3}"
        desc = shunts[name]
        label = re.search(r'schematic-name\s*=\s*"([^"]+)"', desc)[1]
        microohms = int(re.search(r"shunt-res-uohms\s*=\s*<(0x\w+)>", desc)[1], 0)
        mux = int(re.search(r"channel-mux-selection\s*=\s*<(0x\w+)>", desc)[1], 0)
        scale = 2.1978021 * 0.7935698 * 8 * 10 / microohms
        result[mux] = (name, label, scale, False)
    return result


def decode(line):
    chip, count, *fields = line.split()
    count = int(count)
    if not (0 < count < (1 << 20)) or len(fields) != 12:
        raise ValueError("bad meter count or length")
    factors = scales(int(chip))
    result = {}
    for field in fields:
        key, raw = field.split("=")
        name, label, scale, omitted = factors[int(key, 16)]
        if not (0 <= int(raw) < (1 << 41)) or name in result:
            raise ValueError("bad meter value or duplicate rail")
        result[name] = (label, scale * int(raw) / count, omitted)
    return int(chip), count, result


if __name__ == "__main__":
    for line in sys.stdin:
        if not line.strip():
            continue
        chip, count, result = decode(line)
        print(f"S2MPG{chip}, {count} samples, nominal {count/62.5:.2f} s")
        for rail, (name, power, _) in result.items():
            print(f"{rail:<8} {name:<26} {power:9.3f} mW")
