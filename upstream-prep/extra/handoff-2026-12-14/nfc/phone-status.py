#!/usr/bin/env python3
"""Komodo NFC inventory using DT, sysfs paths and local metadata only."""
from pathlib import Path
import os
import re
import subprocess

def query(*args):
    return subprocess.run(args, text=True, capture_output=True, env=dict(os.environ, LC_ALL='C'))

dt = Path('/sys/firmware/devicetree/base').resolve(strict=True)
if b'google,zumapro-komodo' not in (dt/'compatible').read_bytes().split(b'\0'):
    raise SystemExit('Unexpected board')
print('Komodo', os.uname().release, re.search(r'#\d+', Path('/proc/version').read_text()).group())
bus = dt/'soc/usi@10c900c0/i2c@10c90000'
for node in (dt/'soc/syscon@10c21000',dt/'soc/clock-controller@10c00000',
             dt/'soc/system-controller@15460000',bus.parent,bus,bus/'nfc@8',bus/'st21nfc@8'):
    status = node/'status'
    print(node.name, status.read_bytes().rstrip(b'\0').decode() if status.exists() else
          'default' if node.exists() else 'absent')
compat = {s for path in dt.rglob('compatible') for s in path.read_bytes().split(b'\0')}
for name in ('st,st21nfc','st,st54l','nxp,nxp-nci-i2c','st,st21nfcc-i2c'):
    print(name, name.encode() in compat)
print('HSI2C9 adapter',any((p/'of_node').resolve() == bus
                           for p in Path('/sys/bus/i2c/devices').glob('i2c-*')))
print('NFC adapters',len(list(Path('/sys/class/nfc').glob('nfc[0-9]*'))))
print('Clock-out driver bound',any((p/'driver').is_dir()
                                    for p in Path('/sys/bus/platform/devices').glob('exynos-clkout*')))
print('GPA0 fixed DT output on line 1', any((p.parent/'gpios').exists() and
      (p.parent/'gpios').read_bytes()[:4] == bytes.fromhex('00000001')
      for p in dt.glob('soc/pinctrl@154d0000/gpa0-gpio-bank/*/gpio-hog')))
pins = {'gpp19-4','gpp19-5','gph1-3','gph1-6','gpa7-5'}
print('Matching pin groups',sum(bool(pins & set(p.read_bytes().decode().split('\0')))
                                 for p in dt.rglob('samsung,pins')))
for module in ('nfc','nci','nxp_nci','nxp_nci_i2c','st_nci_i2c'):
    p = query('modinfo','-F','name',module)
    print(module,'available',p.returncode == 0,'loaded',(Path('/sys/module')/module).exists())
r = query('modinfo','-F','alias','nxp_nci_i2c')
print('Linux NCI I2C OF alias',any('Cnxp,nxp-nci-i2c' in line for line in r.stdout.splitlines()))
p = query('pacman','-Q','neard')
print('neard',p.stdout.split()[-1] if not p.returncode else 'absent' if 'not found' in p.stderr else 'unknown')
for unit in ('neard.service','omamobile-nfc-open.service'):
    r = query('systemctl','show',unit,'-p','LoadState,ActiveState,UnitFileState')
    print(unit, ' '.join(r.stdout.splitlines()) if not r.returncode else 'unknown')
print('NFC-named sleep hook', any(Path('/usr/lib/systemd/system-sleep').glob('*nfc*')))
print('NFC shell helper',Path('/usr/bin/omamobile-nfc-open').is_file())
