#!/usr/bin/env python3
"""Exercise the new disabled blocks against each local G4 DTB and DTBO 34."""
from pathlib import Path
import re
import sys

import libfdt


class Tree(libfdt.Fdt):
    def __init__(self, path):
        super().__init__(path.read_bytes())

    def node(self, path):
        if isinstance(path, int):
            return path
        if not path.startswith('/'):
            path = self.getprop(self.path_offset('/__symbols__'), path).as_str()
        return self.path_offset(path)

    def ph(self, path):
        result = self.get_phandle(self.node(path))
        assert result
        return result

    def words(self, path, key):
        return self.getprop(self.node(path), key).as_uint32_list()

    def strings(self, path, key):
        return self.getprop(self.node(path), key).as_stringlist()

    def target(self, path, key):
        phandle, = self.words(path, key)
        return self.node_offset_by_phandle(phandle)


def check_new(dt):
    for label in ('usi1', 'hsi2c1', 'csis2'):
        assert dt.strings(label, 'status') == ['disabled']
    assert dt.words('cmu_peric0', 'reg') == [0, 0x10800000, 0x8000]
    assert dt.words('usi1', 'reg') == [0, 0x108800c0, 0x20]
    assert dt.words('usi1', 'ranges') == [0x10880000, 0, 0x10880000, 0x1000]
    assert dt.words('usi1', 'samsung,sysreg') == [dt.ph('sysreg_peric0'), 0]
    assert dt.words('usi1', 'samsung,mode') == [3]
    assert dt.parent_offset(dt.node('hsi2c1')) == dt.node('usi1')
    assert dt.words('hsi2c1', 'reg') == [0x10880000, 0xc0]
    assert dt.words('hsi2c1', 'interrupts') == [0, 642, 4]
    cmu = dt.ph('cmu_peric0')
    assert dt.strings('usi1', 'clock-names') == ['pclk', 'ipclk']
    assert dt.words('usi1', 'clocks') == [cmu, 32, cmu, 31]
    assert dt.strings('hsi2c1', 'clock-names') == ['hsi2c', 'hsi2c_pclk']
    assert dt.words('hsi2c1', 'clocks') == [cmu, 31, cmu, 32]
    assert dt.words('csis2', 'google,csis-link') == [2]
    assert dt.words('csis2', 'phys') == [dt.ph('csis_dcphy'), 2]
    assert dt.words('csis2', 'interrupts') == [0, 469, 4, 0, 479, 4]
    for prop in ('clock-names', 'clocks', 'interrupt-names', 'reg-names'):
        assert dt.getprop(dt.node('csis2'), prop) == dt.getprop(dt.node('csis1'), prop)
    link = dt.words('csis2', 'reg')
    assert link == [0, 0x1c060000, 0x1000, 0, 0x1c320000, 0x2000]
    assert link[3:] == dt.words('csis1', 'reg')[3:]
    assert link[1] - dt.words('csis1', 'reg')[1] == 0x10000


def check_unmodified(out):
    for board in ('komodo', 'tegu', 'comet'):
        check_new(Tree(out / f'{board}-after.dtb'))
        dt = Tree(out / f'{board}-after.raw')
        for path in ('/soc/usi@108800c0', '/soc/csis@1c060000'):
            dt.del_node(dt.path_offset(path))
        dt.pack()
        assert dt.as_bytearray() == (out / f'{board}-before.raw').read_bytes(), board
    front = Tree(out / 'komodo-front.dtb')
    check_new(front)
    check_pin_users(front)
    for label, link in [('cam_main', 0), ('cam_uw', 1), ('cam_front', 6)]:
        src = front.get_path(front.node(label)) + '/port/endpoint'
        dst = front.get_path(front.node(f'csis{link}')) + '/port/endpoint'
        assert front.target(src, 'remote-endpoint') == front.node(dst)
        assert front.target(dst, 'remote-endpoint') == front.node(src)
        assert front.strings(f'csis{link}', 'status') == ['okay']
    print('Komodo, Tegu, Comet: disabled nodes only. Existing DTs identical after removal.')
    print('Separate Komodo front patch: reciprocal endpoints for 0, 1, 6 intact.')


def check_pin_users(dt):
    # Cross-check only pinctrl groups and direct GPIO specifiers in this DT.
    banks = {dt.ph(bank): bank for bank in ('gpp2', 'gpp7', 'gpp24')}
    free = {'gpp2-0', 'gpp2-1', 'gpp2-2', 'gpp7-0', 'gpp24-2'}
    users = {}
    n = depth = 0
    while n >= 0 and depth >= 0:
        j = dt.first_property_offset(n, quiet=(libfdt.NOTFOUND,))
        while j >= 0:
            prop = dt.get_property_by_offset(j)
            if prop.name == 'samsung,pins':
                assert free.isdisjoint(prop.as_stringlist()), dt.get_path(n)
            if prop.name.endswith(('-gpios', '-gpio')) or prop.name == 'gpios':
                cells = prop.as_uint32_list()
                index = 0
                while index < len(cells):
                    bank = cells[index]
                    index += 1
                    if bank == 0:
                        continue
                    count, = dt.words(dt.node_offset_by_phandle(bank), '#gpio-cells')
                    assert index + count <= len(cells)
                    if bank in banks:
                        pin = f'{banks[bank]}-{cells[index]}'
                        assert pin not in free, (pin, dt.get_path(n))
                        users.setdefault(pin, set()).add(prop.name)
                    index += count
            j = dt.next_property_offset(j, quiet=(libfdt.NOTFOUND,))
        n, depth = dt.next_node(n, depth)
    assert users == {'gpp2-3': {'ap2gnss-spi-gpios'}, 'gpp24-1': {'enable-gpios'},
                     'gpp24-3': {'brcm,ble-dbo-gpios'}}
    assert dt.words('csis0', 'phys') == [v for i in (0, 0, 2, 4, 6)
                                       for v in (dt.ph('csis_dcphy'), i)]
    assert dt.strings('csis0', 'interrupt-names')[3] == 'l2'
    assert dt.words('csis0', 'interrupts')[9:12] == [0, 469, 4]
    print('Komodo GPIOs: no competing DT users. CSIS0 still advertises optional l2.')


def check_pins(d, path, pins, function, pull, drive):
    assert d.strings(path, 'samsung,pins') == pins
    assert d.words(path, 'samsung,pin-function') == [function]
    assert d.words(path, 'samsung,pin-pud') == [pull]
    assert d.words(path, 'samsung,pin-drv') == [drive]


def check_stock(d, linux):
    bus = 'hsi2c_1'
    assert d.strings('/', 'compatible')[0] == 'google,ZUMA PRO KOMODO'
    assert d.strings(bus, 'status') == ['okay']
    assert d.words(bus, 'reg') == linux.words('usi1', 'ranges')[1:]
    assert d.words(bus, 'interrupts') == linux.words('hsi2c1', 'interrupts') + [0]
    assert d.words(bus, 'samsung,usi-offset') == linux.words('usi1', 'samsung,sysreg')[1:]
    assert d.words(d.target(bus, 'samsung,usi-phandle'), 'reg') == linux.words('sysreg_peric0', 'reg')
    assert d.words(bus, 'clocks') == [d.ph('clock'), 1329, d.ph('clock'), 1302]
    assert d.words(bus, 'clock-frequency') == [950000]
    assert d.strings(bus, 'pinctrl-names') == ['default', 'on_i2c', 'off_i2c']
    assert d.words(bus, 'pinctrl-0') == d.words(bus, 'pinctrl-2')
    assert d.words(bus, 'gpio_scl') == [d.ph('gpp2'), 0, 1]
    assert d.words(bus, 'gpio_sda') == [d.ph('gpp2'), 1, 1]
    check_pins(d, d.target(bus, 'pinctrl-0'), ['gpp2-0', 'gpp2-1'], 0, 0, 0)
    check_pins(d, d.target(bus, 'pinctrl-1'), ['gpp2-0', 'gpp2-1'], 3, 3, 0)
    fe = '/lwis_isp_fe@1C000000'
    irqs = d.words(fe, 'interrupts')
    names = d.strings(fe, 'interrupt-names')
    assert len(irqs) == 4 * len(names)
    for name, irq in [('isp_fe_ctx2_csis_int0', 469), ('isp_fe_ctx2_csis_int1', 469),
                      ('isp_fe_csis_core_cmn_ctl', 479)]:
        i = names.index(name) * 4
        assert irqs[i:i+4] == [0, irq, 4, 0]
    for i, key in enumerate(('csis-link-phy', 'isp-fe')):
        a = 3 * d.strings(fe, 'reg-names').index(key)
        hi, base, size = d.words(fe, 'reg')[a:a+3]
        top, addr, length = linux.words('csis2', 'reg')[3*i:3*i+3]
        assert hi == top == 0 and base <= addr < addr + length <= base + size

    rail_map = [('pp3200_bb', 'cam_bb', 3200000), ('pp1350', 'cam_1v35', 1350000),
                ('ldo7', 'cam_ldo7', 1150000), ('ldo3', 'cam_ldo3', 2850000),
                ('s2mpg15_ldo12', 'cam_1v8', 1850000), ('ldo5', 'cam_ldo5', 2900000),
                ('gpio3', 'cam_sw3', None)]
    seq = '/module_power_seq@3'
    sensor = '/sensor@3'
    for path, node, address in [(sensor, 'sensor-taotie-tele', 0x33),
                                ('/ois@1', 'ois-humbaba', 0x61),
                                ('/eeprom@3', 'eeprom-humbaba', 0x61)]:
        assert d.strings(path, 'node-name') == [node]
        assert d.target(path, 'i2c-bus') == d.node(bus)
        assert d.words(path, 'i2c-addr') == [address]
        assert d.words(path, 'i2c-lock-group-id') == [3]
        assert d.words(path, 'reset-gpios') == [d.ph('gpp2'), 2, 0]
        assert d.words(path, 'reset_afois-gpios') == [d.ph('gpp24'), 2, 0]
        assert d.target(path, 'power-seq') == d.node(seq)
        assert d.target(path, 'pinctrl-0') == d.node('sensor_mclk3_fn')
        assert d.target(path, 'pinctrl-1') == d.node('sensor_mclk3_out')
        for key, _, _ in rail_map:
            assert d.target(path, key + '-supply') == d.target(sensor, key + '-supply')
    for key, label, uv in rail_map:
        rail = d.target(sensor, key + '-supply')
        if key == 'gpio3':
            assert d.get_path(rail).endswith('/slg51002@75/regulators/gpio3')
            assert linux.get_path(linux.node(label)).endswith('/pmic@75/regulators/sw3')
            continue
        for prop in ['regulator-min-microvolt', 'regulator-max-microvolt']:
            assert d.words(rail, prop) == [uv]
            if key == 's2mpg15_ldo12':
                assert d.get_name(rail) == 'LDO12S' and linux.get_name(linux.node(label)) == 'ldo12s'
                # Firmware-owned. Linux doesn't request a voltage here.
                assert not linux.hasprop(linux.node(label), prop)
            else:
                assert linux.words(label, prop) == [uv]
    check_pins(d, 'sensor_mclk3_fn', ['gpp7-0'], 2, 0, 2)
    check_pins(d, 'sensor_mclk3_out', ['gpp7-0'], 1, 1, 2)
    assert d.strings(sensor, 'clock-names') == ['CIS_CLK2', 'GATE_DFTMUX_CMU_CIS_CLK2']
    assert d.words(sensor, 'clocks') == [d.ph('clock'), 61, d.ph('clock'), 52]
    assert d.words(sensor, 'clock-rates') == [24000000, 0]
    assert d.hasprop(d.node(sensor), 'lwis,power-up-to-suspend')
    names = [key for key, _, _ in rail_map] + ['reset_afois', 'mclk_on']
    types = ['regulator'] * 7 + ['gpio', 'pinctrl']
    assert d.strings(seq, 'power-up-seqs') == names
    assert d.strings(seq, 'power-up-seq-types') == types
    assert d.words(seq, 'power-up-seq-delays-us') == [0, 0, 0, 0, 1000, 1000, 1000, 1000, 0]
    assert d.strings(seq, 'power-down-seqs') == ['mclk_off'] + names[-2::-1]
    assert d.strings(seq, 'power-down-seq-types') == types[::-1]
    assert d.words(seq, 'power-down-seq-delays-us') == [0, 1000, 1000, 1000, 0, 0, 0, 7000, 2000]
    for stage, delay in [('resume', 6000), ('suspend', 1000)]:
        assert d.strings(sensor, stage + '-seqs') == ['reset']
        assert d.strings(sensor, stage + '-seq-types') == ['gpio']
        assert d.words(sensor, stage + '-seq-delays-us') == [delay]


def check_switch(out, gs):
    header = (gs / 'include/linux/mfd/slg51002.h').read_text()
    driver = (gs / 'drivers/regulator/slg51002-regulator.c').read_text()
    linux = (out / 'slg51002-regulator.c').read_text()
    assert re.search(r'#define\s+GPIO3_CTRL\s+SLG51002_MUXARRAY_INPUT_SEL_18\b', header)
    assert re.search(r'#define\s+SLG51002_MUXARRAY_INPUT_SEL_18\s+0x1712\b', header)
    assert 'SLG51002_GPIO_DESC(GPIO3, gpio3,' in driver
    assert '.enable_reg = _id##_CTRL' in driver and '.enable_mask = BIT(0)' in driver
    assert re.search(r'#define\s+SLG51002_SW1_CTRL\s+0x1710\b', linux)
    assert re.search(r'#define\s+SLG51002_SW_EN\s+BIT\(0\)', linux)
    assert '"sw1", "sw2", "sw3", "sw4"' in linux
    assert 'desc->enable_reg = SLG51002_SW1_CTRL + sw;' in linux
    assert 'desc->enable_mask = SLG51002_SW_EN;' in linux
    print('SLG51002 GPIO3 and SW3 both map to 0x1712 bit 0 (driver sources)')


def schema_fixtures(out):
    # dt-schema skips disabled devices. Move an existing graph endpoint to
    # exercise the three new nodes in a disposable, deliberately synthetic DT.
    dt = Tree(out / 'komodo-after.raw')
    dt.resize(dt.totalsize() + 4096)
    usi = '/soc/usi@108800c0'
    i2c = usi + '/i2c@10880000'
    old = '/soc/csis@1c050000'
    new = '/soc/csis@1c060000'
    for path in (usi, i2c, new):
        dt.setprop_str(dt.node(path), 'status', 'okay')
    dt.setprop_str(dt.node(old), 'status', 'disabled')
    endpoint = dt.node(old + '/port/endpoint')
    props = {key: bytes(dt.getprop(endpoint, key))
             for key in ('remote-endpoint', 'bus-type', 'data-lanes', 'phandle')}
    dt.del_node(dt.node(old + '/port'))
    endpoint = dt.add_subnode(dt.add_subnode(dt.node(new), 'port'), 'endpoint')
    for key, value in props.items():
        dt.setprop(endpoint, key, value)
    dt.pack()
    (out / 'fixture.raw').write_bytes(dt.as_bytearray())

    dt.setprop_u32(dt.node(usi), 'samsung,mode', 7)
    dt.delprop(dt.node(i2c), 'interrupts')
    dt.del_node(dt.node(new + '/port'))
    dt.pack()
    (out / 'invalid.raw').write_bytes(dt.as_bytearray())


def merge(stock, version):
    dt = Tree(stock / f'vendor.{version}.dtb')
    assert dt.strings('/', 'compatible') == ['google,zumapro']
    overlay = Tree(stock / 'dtbo.34.dtb')
    assert overlay.words('/', 'board_id') == [0x60806]
    dt.resize(dt.totalsize() + 2 * overlay.totalsize())
    rc = libfdt.fdt_overlay_apply(dt._fdt, overlay._fdt)
    if rc != 0:
        raise ValueError(f'DTBO application failed: {rc}')
    dt.pack()
    return dt


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    out, gs = map(Path, sys.argv[1:])
    check_unmodified(out)
    board = Tree(out / 'komodo-after.dtb')
    for version in range(4, 8):
        check_stock(merge(out, version), board)
    print('DTBO 34 over vendor 4..7: bus, pins, clocks, rails, reset phases and IRQs match')
    check_switch(out, gs)
    schema_fixtures(out)
