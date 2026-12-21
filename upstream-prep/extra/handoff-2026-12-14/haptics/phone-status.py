#!/usr/bin/env python3
"""Read Komodo board and public package metadata only. No device files opened."""
from pathlib import Path
from hashlib import sha256
import os
import re
import subprocess

def run(*args):
    return subprocess.run(args, text=True, capture_output=True, env=dict(os.environ, LC_ALL='C'))

dt = Path('/sys/firmware/devicetree/base').resolve(strict=True)
if b'google,zumapro-komodo' not in (dt/'compatible').read_bytes().split(b'\0'):
    raise SystemExit('Expected Komodo')
print('Komodo',os.uname().release,re.search(r'#\d+',Path('/proc/version').read_text()).group())
bus = dt/'soc/usi@10c900c0/i2c@10c90000'
for n in [dt/'soc/syscon@10c21000',bus.parent,bus]:
    print(n.name,(n/'status').read_bytes().rstrip(b'\0').decode() if (n/'status').exists() else 'no explicit status')
print('DT CS40L26A present', any(b'cirrus,cs40l26a' in p.read_bytes().split(b'\0') for p in dt.rglob('compatible')))
print('HSI2C9 adapter',any((p/'of_node').resolve()==bus for p in Path('/sys/bus/i2c/devices').glob('i2c-*')))
pins = {'gpa6-3','gph2-3','gph2-0'}
print('Pin group overlap',sorted(set().union(*(pins & set(p.read_bytes().decode().split('\0')) for p in dt.rglob('samsung,pins')))))
for mod in ['cs40l26_vibra','cs_dsp','ff_memless']:
    print(mod,'available',run('modinfo','-F','name',mod).returncode==0,'loaded', (Path('/sys/module')/mod).exists())
print('driver alias', 'Ccirrus,cs40l26a' in run('modinfo','-F','alias','cs40l26_vibra').stdout)
print('input endpoint present',any((p/'name').read_text().strip()=='cs40l26_vibra' for p in Path('/sys/class/input').glob('input*')))
for pkg in ('omamobile-device-komodo','feedbackd','omamobile-shell'):
    p = run('pacman','-Q',pkg)
    print(pkg,p.stdout.strip().split()[-1] if p.returncode==0 else 'absent' if 'not found' in p.stderr else 'unknown')
print('fbcli and service binary', Path('/usr/bin/fbcli').is_file(),Path('/usr/lib/feedbackd').is_file())
for root in ['/etc/udev/rules.d','/run/udev/rules.d','/usr/lib/udev/rules.d']:
    entries=[p.read_bytes() for p in Path(root).glob('*.rules') if p.is_file()]
    print(root,'feedback rules',sum(b'FEEDBACKD_TYPE' in s for s in entries),'cs40l26 rule',any(b'cs40l26' in s for s in entries))
for filename in ('cs40l26.wmfw','cs40l26.bin'):
    print(filename,'declared',filename in run('modinfo','-F','firmware','cs40l26_vibra').stdout.splitlines())
    root=Path('/usr/lib/firmware')
    matches=0
    for path in ('updates/'+os.uname().release,'updates',os.uname().release,''):
        for ext in ['', '.xz', '.zst']:
            p=root/path/(filename+ext)
            if p.is_file():
                matches+=1
                print(str(p.relative_to(root)),p.stat().st_size,sha256(p.read_bytes()).hexdigest())
    if not matches:
        print(filename,'missing from normal search paths')
