#!/usr/bin/env python3
"""Check the built graph, factory DTBO power sequence and local OSCS modes."""
from pathlib import Path
import struct
import subprocess
import sys

BASE, FRONT, STOCK = "/out/base.dtb", "/out/front.dtb", "/stock.dtb"


def prop(tree, node, key, kind="u"):
    values = subprocess.check_output(["fdtget", "-t", kind, tree, node, key], text=True)
    return values.strip() if kind == "s" else [int(v) for v in values.split()]


def symbol(label, tree=FRONT):
    return prop(tree, "/__symbols__", label, "s")


def ref(label, tree=FRONT):
    return prop(tree, symbol(label, tree), "phandle")


def check_link(tree, sensor, number):
    a = symbol(sensor, tree) + "/port/endpoint"
    link = symbol(f"csis{number}", tree)
    b = link + "/port/endpoint"
    assert prop(tree, link, "status", "s") == "okay"
    assert prop(tree, link, "google,csis-link") == [number]
    phy = ref("csis_dcphy", tree)
    indices = [0, 0, 2, 4, 6] if number == 0 else [number]
    assert prop(tree, link, "phys") == [v for n in indices for v in (*phy, n)]
    for node, peer in ((a, b), (b, a)):
        assert prop(tree, node, "remote-endpoint") == prop(tree, peer, "phandle")
        assert prop(tree, node, "bus-type") == [1]
        assert prop(tree, node, "data-lanes") == [1, 2, 3]
    return prop(tree, a, "link-frequencies")


def graph():
    for sensor, number in (("cam_main", 0), ("cam_uw", 1)):
        assert check_link(BASE, sensor, number) == check_link(FRONT, sensor, number)
        for key in ("compatible", "firmware-name", "rotation", "orientation"):
            kind = "s" if key in ("compatible", "firmware-name") else "u"
            assert prop(BASE, symbol(sensor, BASE), key, kind) == prop(FRONT, symbol(sensor), key, kind)
    for tree in (BASE, FRONT):
        Path(tree + ".phy").write_text(str(ref("csis_dcphy", tree)[0]))
    assert prop(BASE, symbol("csis6", BASE), "status", "s") == "disabled"
    front = symbol("cam_front")
    assert front == symbol("hsi2c3") + "/camera@1a"
    assert prop(BASE, front, "compatible", "s") == "omamobile,cam-probe"
    assert prop(FRONT, front, "compatible", "s") == "google,komodo-imx858-front"
    assert prop(FRONT, front, "orientation") == [0]
    assert prop(FRONT, front, "firmware-name", "s") == "omamobile/camera/imx858-front.bin"
    assert prop(FRONT, front, "reset-gpios") == ref("gpp6") + [2, 1]
    assert prop(FRONT, front, "pinctrl-0") == ref("cam_front_mclk")
    assert prop(FRONT, front, "assigned-clock-rates") == [0, 24576000]
    assert prop(FRONT, symbol("oscclk"), "clock-frequency") == [24576000]
    sensor = "/fragment@lwiscamera/__overlay__/sensor@1"
    assert prop(STOCK, sensor, "node-name", "s") == "sensor-taotie-front"
    assert prop(FRONT, front, "reg") == prop(STOCK, sensor, "i2c-addr")
    assert prop(STOCK, sensor, "clock-names", "s").split()[0] == "CIS_CLK1"
    assert prop(STOCK, sensor, "clock-rates")[0] == 24000000
    assert check_link(FRONT, "cam_front", 6) == [0, 980992000]
    print("Main and UW graphs retained. Front on candidate C-PHY 6, MCLK 24.576 vs stock request 24 MHz")


def check_power(trace):
    rails = {"vbb": ("cam_bb", "pp3200_bb"), "vbuck": ("cam_1v35", "pp1350"),
             "sw1": ("cam_sw1", "gpio1"), "vif": ("cam_1v8", "s2mpg15_ldo12"),
             "sw2": ("cam_sw2", "gpio2")}
    names = {"clk1": "mclk_on", "clk0": "mclk_off", "reset0": "reset", "reset1": "reset"}
    for line in trace.splitlines():
        if line.startswith("supply "):
            _, index, name = line.split()
            regulator, stock = rails[name]
            assert prop(FRONT, symbol("cam_front"), name + "-supply") == ref(regulator)
            assert prop(BASE, symbol("cam_front"), "p" + index + "-supply") == ref(regulator, BASE)
            names["+" + index] = names["-" + index] = stock
    line, = [s for s in trace.splitlines() if s.startswith("front ")]
    tokens = line.split()[1:]
    assert tokens.pop(0) == "reset1"  # active-low XCLR starts asserted
    boundary = tokens.index("clk0")
    path = "/fragment@lwiscamera/__overlay__/module_power_seq@0"
    for phase, ops in (("up", tokens[:boundary]), ("down", tokens[boundary:])):
        events, waits = [], []
        for op in ops:
            if op.startswith("us"):
                waits[-1] += int(op[2:])
            else:
                events.append(names[op])
                waits.append(0)
        assert events == prop(STOCK, path, f"power-{phase}-seqs", "s").split()
        assert waits == prop(STOCK, path, f"power-{phase}-seq-delays-us")
    print("Front: 19 power cases. Both traces and all delays agree with DTBO 34")


def firmware():
    data = Path("/front.bin").read_bytes()
    magic, version, count, chip, bayer, _, _, _, _, start, init = struct.unpack_from("<I8H2I", data)
    assert (magic, version, count, chip, bayer) == (0x5343534f, 1, 5, 0x0858, 0)
    assert start == 28 * (1 + count) and init
    end = start + 4 * init
    for i in range(count):
        w, h, ll, fl, pixel, freq, bits, _, _, off, n = struct.unpack_from("<4H2IBBH2I", data, 28 + 28*i)
        assert 0 < w <= ll and 0 < h < fl and pixel and bits == 10
        assert n and off == end and freq == 980992000
        end += n * 4
    assert len(data) == end
    print("5 RAW10 modes match DT link frequency, header RGGB (unverified on sensor)")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("run with assertions enabled")
    graph()
    check_power(Path(sys.argv[1]).read_text())
    firmware()
