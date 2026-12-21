#!/usr/bin/env python3
"""Compare actual C traces and the disposable DT graph with the owner's DTBO."""
from pathlib import Path
import runpy
import subprocess
import sys

import libfdt


common = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'camera-tele' / 'check-board.py'))
Tree = common['Tree']
rails = {'pp3200_bb': ('vbb', 'cam_bb'), 'pp1350': ('vbuck', 'cam_1v35'),
         'ldo7': ('vdig', 'cam_ldo7'), 'ldo3': ('vana', 'cam_ldo3'),
         's2mpg15_ldo12': ('vif', 'cam_1v8'), 'ldo5': ('vaux', 'cam_ldo5'),
         'gpio3': ('sw3', 'cam_sw3')}


def graph(t, stock, enabled):
    cam = 'cam_tele'
    assert t.get_path(t.node(cam)) == '/soc/usi@108800c0/i2c@10880000/camera@33'
    assert t.strings(cam, 'compatible') == ['google,komodo-imx858-tele']
    assert t.strings(cam, 'firmware-name') == ['omamobile/camera/imx858-tele.bin']
    assert t.words(cam, 'reg') == stock.words('/sensor@3', 'i2c-addr')
    assert t.first_subnode(t.node('hsi2c1')) == t.node(cam)
    assert t.next_subnode(t.node(cam), quiet=(libfdt.NOTFOUND,)) == -libfdt.NOTFOUND
    assert t.words('hsi2c1', 'clock-frequency') == stock.words('hsi2c_1', 'clock-frequency')
    for k in ('usi1', 'hsi2c1', cam, 'csis2'):
        assert t.strings(k, 'status') == ['okay' if enabled else 'disabled']
    assert t.words(cam, 'orientation') == [1]
    assert t.words(cam, 'assigned-clocks') == [t.ph('cmu_top'), 62, t.ph('cmu_top'), 64]
    assert t.words(cam, 'assigned-clock-parents') == [t.ph('oscclk'), 0]
    assert t.words(cam, 'clocks') == [t.ph('cmu_top'), 64]
    assert t.words(cam, 'assigned-clock-rates') == [0, 24576000]
    assert t.words(cam, 'reset-gpios') == [t.ph('gpp2'), 2, 1]
    assert t.words(cam, 'afois-reset-gpios') == [t.ph('gpp24'), 2, 1]
    assert t.strings(cam, 'pinctrl-names') == ['default', 'stream']
    for n, pair in enumerate([('tele_i2c_in', 'tele_mclk_out'), ('tele_i2c_fn', 'tele_mclk_fn')]):
        key = f'pinctrl-{n}'
        assert t.words(cam, key) == [t.ph(k) for k in pair]
        peer = [stock.target('hsi2c_1', key), stock.target('/sensor@3', f'pinctrl-{1-n}')]
        for pin, factory in zip(pair, peer):
            for prop in ('pins', 'pin-function', 'pin-pud', 'pin-drv'):
                assert (t.getprop(t.node(pin), 'samsung,' + prop) ==
                        stock.getprop(factory, 'samsung,' + prop)), (pin, prop)
    assert t.words('tele_mclk_out', 'samsung,pin-val') == [0]
    for name, reg in rails.values():
        assert t.target(cam, name + '-supply') == t.node(reg)
    peers = [('cam_main', 0), ('cam_uw', 1), ('cam_front', 6)]
    for label, _ in peers:
        for name in ['vbb', 'vbuck', 'vif']:
            peer_key = 'vio' if label == 'cam_main' and name == 'vif' else name
            assert t.target(cam, name + '-supply') == t.target(label, peer_key + '-supply')
    assert t.target(cam, 'vaux-supply') == t.target('cam_main', 'vaux-supply')
    for sensor, link in peers + [(cam, 2)]:
        csis = 'csis' + str(link)
        a = t.get_path(t.node(sensor)) + '/port/endpoint'
        b = t.get_path(t.node(csis)) + '/port/endpoint'
        for src, dst in [(a, b), (b, a)]:
            assert t.target(src, 'remote-endpoint') == t.node(dst)
            assert t.words(src, 'bus-type') == [1]
            assert t.words(src, 'data-lanes') == [1, 2, 3]
        if link == 2:
            assert t.words(a, 'link-frequencies') == [0, 980992000]
        if enabled:
            assert t.words(csis, 'phys') == [t.ph('csis_dcphy'), link]
            assert t.words(csis, 'interrupts') == [0, 467 + link, 4, 0, 479, 4]
            assert t.strings(csis, 'interrupt-names') == ['link', 'core']
            assert not t.hasprop(t.node(csis), 'phy-names')
    if not enabled:
        common['check_new'](t)
        assert t.strings('csis0', 'interrupt-names') == ['link', 'core', 'l0', 'l2', 'l4', 'l6']


def sequence(stock, path, phase, enable):
    names = stock.strings(path, phase + '-seqs')
    delays = stock.words(path, phase + '-seq-delays-us')
    assert len(names) == len(delays)
    actions = []
    for name, us in zip(names, delays):
        if name in rails:
            ops = [('+' if enable else '-') + rails[name][0]]
        elif name == 'reset_afois':
            ops = ['af0' if enable else 'af1']
        elif name == 'reset':
            ops = ['reset0' if enable else 'reset1']
        elif name == 'mclk_on':
            ops = ['clock1', 'pins1']
        elif name == 'mclk_off':
            ops = ['pins0', 'clock0']
        else:
            raise AssertionError(name)
        actions += ops
        if us:
            actions.append('us' + str(us))
    return actions


def traces(stock, out):
    sensor = '/sensor@3'
    path = stock.get_path(stock.target(sensor, 'power-seq'))
    up = (['reset1', 'af1'] + sequence(stock, path, 'power-up', True)
          + sequence(stock, sensor, 'resume', True))
    down = (sequence(stock, sensor, 'suspend', False)
            + sequence(stock, path, 'power-down', False))

    def expected(error):
        if error == 'none':
            return up + down
        attempted = up[:up.index(error)+1]
        # Reverse only successful regulator enables. A failed GPIO release
        # or pin change can take effect and must be actively undone.
        if error in ('reset1', 'af1', '+vbb'):
            return attempted
        if error.startswith('+'):
            last = [op for op in attempted[:-1] if op.startswith('+')][-1]
            return attempted + down[down.index('-' + last[1:]):]
        if error in ('af0', 'clock1'):
            return attempted + down[down.index('af1'):]
        assert error in ('pins1', 'reset0')
        return attempted + down

    errors = [op for op in up if not op.startswith('us')]
    cases = {('none', 'none', 0)} | {(op, 'none', 0) for op in errors}
    for op in down:
        if op.startswith('us') or op == 'clock0':
            continue
        for prior in ['none', 'reset0']:
            cases.add((prior, op, 0))
            cases.add((prior, op, 1))
    seen = set()
    logs = (out / 'sequence.log').read_text().splitlines()
    assert logs.count('probe 17') == 1
    assert logs.count('resources 25') == 1
    assert logs.count('other 21') == 1
    for line in logs:
        if line.startswith('tele '):
            _, peers, fail, off, drop, *ops = line.split()
            key = int(peers), fail, off, int(drop)
            assert key not in seen
            seen.add(key)
            assert ops == expected(fail), (key, ops, expected(fail))
    assert seen == {(p, *case) for p in range(8) for case in cases}
    print(f'{len(seen)} tele power traces across all 8 peer combinations')
    print('17 probe/remove cases, 25 tele resource failures and 21 legacy/front fault cases passed')
    print('Power, suspend/resume, delays and partial unwinds verified against stock DTBO 34')


def schema(out):
    def validate(path):
        result = subprocess.run(['dt-validate', '-s', str(out / 'schema'),
                                 '-l', 'sony,imx386:google,gs201-csis:i2c-exynos5', str(path)],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return result.stdout
    valid = out / 'active.dtb'
    report = validate(valid)
    assert not report.strip(), report

    # Each invalid board differs from the validated one by exactly one property.
    bad = [('cam_tele', name + '-supply', None) for name, _ in rails.values()]
    bad += [('cam_tele', 'afois-reset-gpios', None), ('cam_tele', 'reset-gpios', None),
            ('cam_tele', 'orientation', 0), ('cam_tele', 'reg', 0x1a),
            ('cam_tele', 'pinctrl-1', None), ('cam_tele', 'pinctrl-names', None),
            ('cam_tele_out', 'bus-type', 4), ('cam_tele_out', 'data-lanes', 1),
            ('cam_front', 'sw1-supply', None), ('cam_uw', 'vdig-supply', None)]
    paths = []
    for i, (node, key, value) in enumerate(bad):
        t = Tree(valid)
        if value is None:
            t.delprop(t.node(node), key)
        else:
            t.setprop_u32(t.node(node), key, value)
        t.pack()
        temp = out / f'invalid-{i}.dtb'
        paths.append(temp)
        temp.write_bytes(t.as_bytearray())
    result = subprocess.run(['dt-validate', '-s', str(out / 'schema'), '-l', 'sony,imx386',
                             *map(str, paths)], check=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    for path, (_, prop, _) in zip(paths, bad):
        assert any(path.name + ':' in line and prop in line for line in result.stdout.splitlines()), prop
    print(f'Schema: valid four-camera graph, {len(paths)} malformed sensor nodes rejected')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    dt, out = map(Path, sys.argv[1:])
    stock = common['merge'](dt, 7)
    base = Tree(out / 'base.dtb')
    common['check_new'](base)
    common['check_pin_users'](base)
    common['check_stock'](stock, base)
    graph(Tree(out / 'disabled.dtb'), stock, False)
    graph(Tree(out / 'active.dtb'), stock, True)
    traces(stock, out)
    schema(out)
