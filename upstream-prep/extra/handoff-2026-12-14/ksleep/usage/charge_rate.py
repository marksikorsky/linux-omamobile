#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read net charge into this Komodo's cell. Run from stdin via the existing SSH helper."""
from pathlib import Path
import argparse
import sys
import time


def net(first, last):
    elapsed = last[0] - first[0]
    if elapsed <= 0:
        raise ValueError("clock did not advance")
    # QH.QL wraps at 32 bits. On the verified 2 mOhm board 1 QH = 2.5 mAh.
    ticks = ((last[1] - first[1] + 2**31) % 2**32) - 2**31
    ma = ticks * 9000 / (65536 * elapsed)
    return ma, ma * (first[2] + last[2]) / 2e9


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", nargs="?", default=26, type=int)
    seconds = parser.parse_args().seconds
    if not 10 <= seconds <= 300:
        parser.error("use 10 to 300 seconds")
    sys.path.insert(0, "/var/lib/k1214")
    import cp2_core as c
    import cp2_rtc as t
    gauge = Path(t.GAUGE)
    c.require(c.read(gauge / "name") == "max77779-fg" and
              (gauge / "of_node/shunt-resistor-micro-ohms").read_bytes()
              == (2000).to_bytes(4, "big"), "unsupported battery gauge or shunt")

    def sample():
        c.require(c.read(c.BATTERY + "status") == "Charging" and
                  c.read("/sys/class/power_supply/max77779-charger/online") == "1",
                  "charging stopped or cable unplugged")
        q = t.qread()
        stamp = t.uptime()
        voltage, capacity, temp = (int(c.read(c.BATTERY + name))
                                   for name in ("voltage_now", "capacity", "temp"))
        print(time.strftime("%H:%M:%S"), stamp, q, voltage, f"{capacity}%",
              f"{temp / 10:.1f} C", flush=True)
        return stamp, q, voltage

    begin = sample()
    time.sleep(seconds)
    end = sample()
    ma, watts = net(begin, end)
    print(f"Net battery {ma:.1f} mA, {watts:.2f} W over {end[0]-begin[0]:.2f} s")


if __name__ == "__main__":
    main()
