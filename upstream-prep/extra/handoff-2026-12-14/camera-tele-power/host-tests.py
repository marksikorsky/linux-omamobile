#!/usr/bin/env python3
"""Build mock tests from the exact driver source used by Kbuild."""
from pathlib import Path
import subprocess
import sys


def section(body, start, end):
    i = body.index(start)
    return body[i:body.index(end, i)]


def execute(name, src, *flags):
    subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', '-I.',
                    *flags, '-o', name, src], check=True)
    return subprocess.check_output(['./' + name], text=True)


def power(source, original=False):
    types = section(source, 'static const char * const imx386_supply_names',
                    'static const u32 imx386_mbus_codes')
    fields = section(source, 'struct imx386 {', 'struct v4l2_ctrl_handler ctrls')
    Path('fields.h').write_text(fields[fields.index('struct clk *mclk;'):])
    Path('types.h').write_text(types)
    start = 'static const struct {\n\tconst char *name;' if original else 'static int imx858_disable('
    routines = section(source, start, '/* ----')
    if not original:
        routines += section(source, 'static int imx386_get_supplies(', 'static int imx386_probe(')
        Path('match.h').write_text(
            section(source, '#define IMX386_REG_CHIP_ID', '#define IMX386_REG_EXPOSURE') +
            section(source, 'static const struct of_device_id imx386_of_match', 'MODULE_DEVICE_TABLE'))
        Path('probe.h').write_text(
            section(source, 'static int imx386_identify(', 'static int imx386_get_supplies(') +
            section(source, 'static int imx386_probe(', 'static DEFINE_RUNTIME_DEV_PM_OPS'))
    Path('power.h').write_text(routines)
    opts = ['-DORIGINAL'] if original else []
    result = execute('power', '/lab/test-sequence.c', *opts)
    if not original:
        checked = execute('sanitized', '/lab/test-sequence.c', '-O1', '-g', '-fno-omit-frame-pointer',
                          '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie')
        assert checked == result
    return result


def modes(source):
    Path('mode-types.h').write_text(section(source, '#define IMX386_FW_MAGIC',
                                            'static const char * const imx386_supply_names'))
    Path('modes.h').write_text(section(source, 'static int imx386_parse_regs(',
                                      'static unsigned int imx386_link_freq_index('))
    # Share the exact test vectors with the front driver, selecting its module pointer.
    template = Path('/front/test-modes.c').read_text().replace('bool komodo_front;', 'const void *module;')
    template = template.replace('.komodo_front = front', '.module = front ? &sensor : NULL')
    for key in ['front', 'tele']:
        mock = template
        if key == 'tele':
            mock = (mock.replace('3840', '4032').replace('2736', '3024')
                    .replace('num_modes == 5', 'num_modes == 4').replace('front.bin', 'tele.bin'))
        Path('modes.c').write_text(mock)
        print(key, execute('modes', 'modes.c').strip())


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    original, source = [Path(fn).read_text() for fn in sys.argv[1:]]
    base = power(original, True)
    patched = power(source)
    assert len(base.splitlines()) == 33
    assert patched.startswith(base)
    print('Legacy and front driver: 33 matching power traces')
    Path('/out/sequence.log').write_text(patched)
    modes(source)
