#!/usr/bin/env python3
"""Exercise the compiled board settings with the local driver's own functions."""
from pathlib import Path
import subprocess
import sys

if not __debug__:
    raise SystemExit('Assertions required')
out = Path(sys.argv[1]).resolve()
src = (out/'cs40l26-vibra.c').read_text()
limits = [int(x) for x in (out/'limits.txt').read_text().split()]
assert len(limits) == 5 and 'input->name = "cs40l26_vibra";' in src
assert 'input_set_capability(input, EV_FF, FF_RUMBLE)' in src
assert 'input_ff_create_memless(input, NULL, cs40l26_play_effect)' in src
assert 'CS40L26_MBOX_PREVENT_HIBER' in src


def cut(start,end):
    i = src.index(start)
    return src[i:src.index(end,i)]


(out/'haptic-defines.h').write_text(
    cut('/* Control port registers */','module_param(max_buzz_ms') +
    '\n#define BOARD_LIMITS '+','.join(map(str,limits))+'\n')
(out/'haptic-code.h').write_text(
    cut('static int cs40l26_boost_config(', 'static int cs40l26_dsp_post_run(') +
    'static int configure(struct cs40l26 *cs40l26) { int ret;\n' +
    cut('ret = cs40l26_vpbr_config(cs40l26);','static const struct cs_dsp_client_ops') +
    cut('static int cs40l26_buzz(', 'static void cs40l26_play_work('))
source = Path(__file__).with_name('test-haptics.c')
for name,flags in [('native',[]),('ASan/UBSan',['-fsanitize=address,undefined','-fno-sanitize-recover=all'])]:
    binary = out/'test-haptics'
    print(name,flush=True)
    subprocess.run(['cc','-std=gnu11','-O1','-Wall','-Wextra','-Werror',*flags,
                    '-I',str(out),str(source),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
