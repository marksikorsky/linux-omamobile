"""Generate a boot-local overlay from the checked Komodo factory timings."""
from pathlib import Path
import re
patch=(Path(__file__).resolve().parents[2]/'cpuidle/02-komodo-idle-states.patch').read_text()
lines=[s[1:] for s in patch.splitlines() if s.startswith('+') and not s.startswith('+++')]
body='\n'.join(lines[1:]+['};'])
assert body.count('status = "disabled";')==3 and body.count('0x00010000')==3
assert body.count('local-timer-stop;')==3 and 'power-domains' not in body
assert re.findall(r'cpu-idle-states = <&komodo_(\w+)_sleep>;',body)==['a520']*4+['a720']*3+['x4']
body=body.replace('\t\t\tstatus = "disabled";','')
for i in range(8):
    before=f'&cpu{i} {{'
    assert body.count(before)==1
    body=body.replace(before,'&{/cpus/cpu@%x} {'%(i<<8))
print('/dts-v1/;\n/plugin/;\n'+body)
