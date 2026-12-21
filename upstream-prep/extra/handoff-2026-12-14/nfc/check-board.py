#!/usr/bin/env python3
"""Compare the disabled Komodo NFC description to all four factory G4 DTBs."""
from pathlib import Path
from struct import pack, iter_unpack
import runpy
import sys

if not __debug__:
    raise RuntimeError("Assertions required")
helpers = runpy.run_path(str(Path(__file__).resolve().parents[1]/'camera-tele/check-board.py'))
Tree = helpers['Tree']
out = Path(sys.argv[1])


def nodes(dt):
    n = depth = -1
    while True:
        n, depth = dt.next_node(n, depth)
        if n < 0 or depth < 0:
            return
        yield n


def properties(dt):
    result = {}
    for n in nodes(dt):
        path = dt.get_path(n)
        fields = result[path] = {}
        k = dt.first_property_offset(n, quiet=(1,))
        while k >= 0:
            prop = dt.get_property_by_offset(k)
            fields[prop.name] = bytes(prop)
            k = dt.next_property_offset(k, quiet=(1,))
    return result


def cells(blob):
    return [x for x, in iter_unpack('>I', blob)]


def path(dt, label):
    return dt.get_path(dt.node(label))


def shared_pin(dt):
    # Only factory wiring metadata. Never read a secure device or its contents.
    chip, = [n for n in nodes(dt) if dt.getprop(n,'power_mode',quiet=(1,)) == b'ST54L\0']
    assert dt.words(chip, 'ese_chip_enable-gpio') == [dt.ph('gpa0'),1,0]


def pin(dt, n, names, pull, function=None):
    assert dt.strings(n, 'samsung,pins') == names
    for key, value in [('pin-pud',pull),('pin-pud-pdn',pull),('pin-con-pdn',3)]:
        assert dt.words(n,'samsung,'+key) == [value]
    if function is not None:
        assert dt.words(n,'samsung,pin-function') == [function]
        assert dt.words(n,'samsung,pin-drv') == [0]


def stock(dt):
    assert dt.strings('/','compatible')[0] == 'google,ZUMA PRO KOMODO'
    bus = 'hsi2c_9'
    assert dt.words(bus, 'reg') == [0,0x10c90000,0x1000]
    assert dt.words(bus, 'samsung,usi-offset') == [4]
    assert dt.words(bus, 'interrupts') == [0,657,4,0]
    assert dt.words(bus, 'clock-frequency') == [950000]
    assert dt.target(bus,'pinctrl-0') == dt.node('hsi2c9_bus')
    pin(dt, 'hsi2c9_bus', ['gpp19-4','gpp19-5'], 0, 2)
    for client, addr in [('eusb-repeater@3E',0x3e),('cs40l26a@43',0x43),('st21nfc@8',8)]:
        node = path(dt, bus)+'/'+client
        assert dt.words(node,'reg') == [addr]
        assert dt.strings(node,'status')[0] in ('okay','ok')
    n = path(dt,bus)+'/st21nfc@8'
    assert dt.strings(n,'compatible') == ['st,st21nfc']
    assert dt.words(n,'irq-gpios') == [dt.ph('gpa7'),5,0]
    assert dt.target(n,'interrupt-parent') == dt.node('gpa7')
    assert dt.words(n,'interrupts') == [5,0,0]
    assert dt.words('gpa7','interrupts')[20:24] == [0,41,4,0]
    assert dt.words(n,'reset-gpios') == [dt.ph('gph1'),6,0]
    assert dt.words(n,'pidle-gpios') == [dt.ph('gph1'),3,0]
    reset,idle = map(dt.node_offset_by_phandle,dt.words(n,'pinctrl-0'))
    pin(dt,reset,['gph1-6'],0)
    pin(dt,idle,['gph1-3'],1)
    assert dt.words(n,'pmu_clk_pad') == [0x3e84]
    assert dt.getprop(dt.node(n),'st,extpad_control_en') == b''
    shared_pin(dt)


def linux(dt, active=False):
    state = ['okay' if active else 'disabled']
    bus='hsi2c9'
    n = path(dt,bus)+'/nfc@8'
    for name in ['sysreg_peric1','usi9',bus,n]:
        assert dt.strings(name,'status') == state, name
    for name in ['pinctrl_alive','pinctrl_hsi1','pinctrl_peric1','cmu_peric1','pmu_system_controller']:
        assert dt.strings(name,'status') == ['okay']
    assert dt.words('usi9','samsung,sysreg') == [dt.ph('sysreg_peric1'),4]
    assert dt.words('usi9','samsung,mode') == [3]
    assert dt.parent_offset(dt.node(bus)) == dt.node('usi9')
    assert dt.words('usi9','reg') == [0,0x10c900c0,0x20]
    assert dt.words('usi9','ranges') == [0x10c90000,0,0x10c90000,0x1000]
    cmu=dt.ph('cmu_peric1')
    assert dt.words('usi9','clocks') == [cmu,7,cmu,6]
    assert dt.words(bus,'clocks') == [cmu,6,cmu,7]
    assert dt.words(bus,'reg') == [0x10c90000,0xc0]
    assert dt.words(bus,'interrupts') == [0,657,4]
    assert dt.words(bus,'clock-frequency') == [950000]
    pin(dt,dt.target(bus,'pinctrl-0'),['gpp19-4','gpp19-5'],0,2)
    assert dt.parent_offset(dt.target(bus,'pinctrl-0')) == dt.node('pinctrl_peric1')
    assert dt.strings(n,'compatible') == ['st,st54l','nxp,nxp-nci-i2c']
    assert dt.words(n,'reg') == [8]
    assert dt.words(n,'enable-gpios') == [dt.ph('gph1'),6,0]
    assert dt.target(n,'interrupt-parent') == dt.node('gpa7')
    assert dt.words(n,'interrupts') == [5,4]
    assert dt.words('gpa7','interrupts')[15:18] == [0,41,4]
    assert dt.words(n,'clocks') == [dt.ph('pmu_system_controller'),0]
    assert dt.words('pmu_system_controller','#clock-cells') == [1]
    assert dt.strings('pmu_system_controller','compatible')[0] == 'google,zumapro-pmu'
    reset,idle = map(dt.node_offset_by_phandle,dt.words(n,'pinctrl-0'))
    pin(dt,reset,['gph1-6'],0)
    pin(dt,idle,['gph1-3'],1)
    for p in (reset,idle):
        assert dt.parent_offset(p) == dt.node('pinctrl_hsi1')
    # No owner or fixed high output for the shared chip enable is added.
    assert dt.first_subnode(dt.node('gpa0'),quiet=(1,)) == -1
    return n


def compare(a,b,expected):
    before,after=properties(a),properties(b)
    assert set(after)-set(before) == expected
    assert not set(before)-set(after)
    old={a.get_phandle(n):a.get_path(n) for n in nodes(a) if a.get_phandle(n)}
    new={b.get_phandle(n):b.get_path(n) for n in nodes(b) if b.get_phandle(n)}
    for p, props in before.items():
        if p == '/__symbols__':
            assert all(after[p][k] == v for k,v in props.items())
            continue
        added = set(after[p])-set(props)
        assert added == ({'clock-frequency','pinctrl-names','pinctrl-0'}
                         if p==path(a,'hsi2c9') else set()), (p,added)
        for k,v in props.items():
            other=after[p][k]
            if v == other:
                continue
            # DTC assigns different phandle numbers when adding references.
            assert len(v)==len(other) and len(v)%4 == 0
            for x,y in zip(cells(v),cells(other)):
                assert x == y or (x in old and old[x] == new.get(y)), (p,k,x,y)


for i in range(4,8):
    stock(helpers['merge'](out,i))
print('DTBO 34 x 4 G4 DTBs agree on HSI2C9, 3 clients, ST54L control lines and pad')
base,bus,dt=(Tree(out/(p+'.dtb')) for p in ['base','bus','nfc'])
assert bus.strings('hsi2c9','status') == ['disabled']
assert bus.first_subnode(bus.node('hsi2c9'),quiet=(1,)) == -1
n = linux(dt)
added={path(dt,'komodo_hsi2c9_bus')}
compare(base,bus,added)
compare(base,dt,added | {n,path(dt,'komodo_nfc_reset'),path(dt,'komodo_nfc_pidle')})
print('Disabled bus and controller, PMU pad 0, clocks, GPIO and IRQ wiring OK')

# Synthetic status and corruptions in temporary memory only.
dt.resize(dt.totalsize()+1024)
for label in ['sysreg_peric1','usi9','hsi2c9',n]:
    dt.setprop(dt.node(label),'status',b'okay\x00')
linux(dt,True)
dt.pack()
(out/'fixture.raw').write_bytes(dt.as_bytearray())
bad=[
    ('sysreg_peric1','status',b'disabled\0'),('usi9','status',b'disabled\0'),
    ('hsi2c9','clock-frequency',[400000]),('hsi2c9','interrupts',[0,658,4]),
    ('usi9','samsung,sysreg',[dt.ph('sysreg_peric1'),0]),
    ('hsi2c9','clocks',dt.words('usi9','clocks')),
    (n,'compatible',b'nxp,nxp-nci-i2c\x00'),(n,'reg',[9]),
    (n,'clocks',[dt.ph('pmu_system_controller'),1]),(n,'interrupts',[5,1]),
    (n,'interrupts',[6,4]), (n,'enable-gpios',[dt.ph('gph1'),6,1]),
    (n,'enable-gpios',[dt.ph('gpa0'),1,0]),
    ('komodo_nfc_pidle','samsung,pin-pud',[0]),
    ('komodo_hsi2c9_bus','samsung,pin-function',[3])]
for i,(label,key,value) in enumerate(bad):
    broken = Tree(out/'fixture.raw')
    broken.resize(broken.totalsize()+128)
    raw = value if isinstance(value,bytes) else pack('>'+str(len(value))+'I',*value)
    broken.setprop(broken.node(label),key,raw)
    try:
        linux(broken,True)
    except AssertionError:
        continue
    raise AssertionError(('unexpected acceptance',i,label,key))
print(len(bad),'invalid wiring variants rejected')
dt.delprop(dt.node(n),'enable-gpios')
dt.delprop(dt.node('hsi2c9'),'interrupts')
dt.pack()
(out/'invalid.raw').write_bytes(dt.as_bytearray())
