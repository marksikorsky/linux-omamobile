#!/usr/bin/env python3
"""Check the physical path and actuator limits against Komodo DTBO 34."""
from pathlib import Path
import runpy
from struct import pack
import sys

if not __debug__:
    raise SystemExit('Assertions required')
helpers = runpy.run_path(str(Path(__file__).resolve().parents[1]/'camera-tele/check-board.py'))
Tree = helpers['Tree']
out = Path(sys.argv[1])


def check_dt(dt, stock=False, combined=False):
    bus = 'hsi2c_9' if stock else 'hsi2c9'
    parent = dt.get_path(dt.node(bus))
    n = parent + ('/cs40l26a@43' if stock else '/haptic-driver@43')
    assert dt.words(bus,'clock-frequency') == [950000]
    assert dt.strings(dt.target(bus,'pinctrl-0'),'samsung,pins') == ['gpp19-4','gpp19-5']
    assert dt.strings(n,'compatible') == ['cirrus,cs40l26a']
    assert dt.words(n,'reg') == [0x43]
    assert dt.target(n,'interrupt-parent') == dt.node('gpa6')
    assert dt.words(n,'reset-gpios') == [dt.ph('gph2'),3,1]
    assert dt.strings(n,'pinctrl-names') == ['default']
    if stock:
        assert dt.strings('/','compatible')[0] == 'google,ZUMA PRO KOMODO'
        assert dt.words(bus,'reg') == [0,0x10c90000,0x1000]
        assert dt.strings(n,'status') == ['okay']
        assert dt.words(n,'interrupts') == [3,0,0]
        assert dt.words('gpa6','interrupts')[12:16] == [0,33,4,0]
        irq,reset,trig = map(dt.node_offset_by_phandle,dt.words(n,'pinctrl-0'))
        assert dt.strings(irq,'samsung,pins') == ['gpa6-3']
        assert dt.words(irq,'samsung,pin-function') == [15]
        assert dt.words(irq,'samsung,pin-pud') == [0]
        assert dt.strings(trig,'samsung,pins') == ['gph2-0']
        assert dt.getprop(dt.node(n),'cirrus,vpbr-enable') == b''
        assert dt.words(n,'cirrus,pm-active-timeout-ms') == [5]
        keys = ('bst-ipk-microamp','bst-ctl-microvolt','vpbr-thld-uv','f0-default','redc-default')
    else:
        assert dt.words(bus,'reg') == [0x10c90000,0xc0]
        assert dt.parent_offset(dt.node(bus)) == dt.node('usi9')
        for label in ('sysreg_peric1','usi9',bus,n):
            assert dt.strings(label,'status') == ['disabled']
        assert dt.words(n,'interrupts') == [3,8]  # inferred type, stock specifies 0
        assert dt.words('gpa6','interrupts')[9:12] == [0,33,4]
        reset = dt.target(n,'pinctrl-0')
        assert dt.parent_offset(reset) == dt.node('pinctrl_hsi1')
        nodes = []
        child = dt.first_subnode(dt.node(bus))
        while child >= 0:
            nodes.append(dt.get_name(child))
            child = dt.next_subnode(child,quiet=(1,))
        assert sorted(nodes) == (['haptic-driver@43','nfc@8'] if combined else ['haptic-driver@43'])
        if combined:
            assert dt.strings(parent+'/nfc@8','status') == ['disabled']
            assert dt.words(parent+'/nfc@8','reg') == [8]
        keys = ('boost-peak-microamp','boost-ctl-microvolt','vpbr-threshold-microvolt',
                'lra-f0-hz','lra-redc-micro-ohms')
    assert dt.strings(reset,'samsung,pins') == ['gph2-3']
    for key, expected in [('function',1),('pud',0),('con-pdn',3),('pud-pdn',0)]:
        assert dt.words(reset,'samsung,pin-'+key) == [expected]
    values = [dt.words(n,'cirrus,'+k)[0] for k in keys]
    raw = values[:3] + (values[3:] if stock else [values[3] << 14, (values[4] << 15)//1000000])
    assert raw == [2500000,11000000,3008000,0x208000,0x68000]
    if not stock:
        assert values[3:] == [130,13000000]
    return n,values


for i in range(4,8):
    check_dt(helpers['merge'](out,i),stock=True)
print('Four G4 DTBs + DTBO 34 agree on the bus, pins and Komodo actuator defaults')
dt = Tree(out/'haptics.dtb')
n,values = check_dt(dt)
assert check_dt(Tree(out/'combined.dtb'),combined=True) == (n,values)
(out/'limits.txt').write_text(' '.join(map(str,values)))
bad = [
    (n,'cirrus,lra-f0-hz',[162]),(n,'cirrus,lra-redc-micro-ohms',[14100007]),
    (n,'cirrus,boost-ctl-microvolt',[10000000]),(n,'cirrus,boost-peak-microamp',[4500000]),
    (n,'cirrus,vpbr-threshold-microvolt',[3000000]),(n,'reg',[8]),
    (n,'reset-gpios',[dt.ph('gph2'),3,0]),(n,'interrupts',[2,8]),
    ('komodo_haptic_reset','samsung,pin-con-pdn',[0]),
    ('hsi2c9','clock-frequency',[400000]),
    *((label,'status',b'okay\0') for label in [n,'hsi2c9','usi9','sysreg_peric1'])]
for label,key,val in bad:
    broken = Tree(out/'haptics.dtb')
    data = val if isinstance(val,bytes) else pack('>'+str(len(val))+'I',*val)
    broken.setprop(broken.node(label),key,data)
    try:
        check_dt(broken)
    except AssertionError:
        continue
    raise AssertionError((label,key,val))
print('Disabled HSI2C9 and clients OK, rejected',len(bad),'mutations including Tegu values')
# dt-schema skips some required properties when the node is disabled.
# Validate a synthetic enabled tree in private scratch space as well.
paths = [dt.get_path(dt.node(label)) for label in ('sysreg_peric1','usi9','hsi2c9',n)]
dt = Tree(out/'haptics.raw')
for label in paths:
    dt.setprop(dt.node(label),'status',b'okay\0')
dt.pack()
(out/'fixture.raw').write_bytes(dt.as_bytearray())
dt.delprop(dt.node(n),'reset-gpios')
dt.pack()
(out/'invalid.raw').write_bytes(dt.as_bytearray())
