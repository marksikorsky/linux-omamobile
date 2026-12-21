"""Use an eSIM-compatible local sitd while the original package is unchanged."""
import configparser
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent
STOCK = Path('/usr/bin/omamobile-sitd')
LIB = Path('/usr/lib/omamobile-sit')
CFG = Path('/etc/omamobile/modem-sit.conf')
TEMP = Path('/run/omamobile-sit/komodo-radio.conf')


def require(ok):
    if not ok:
        raise ValueError('overlay check failed')


def verify():
    pins = json.loads((BASE / 'pins.json').read_text())
    sources = [*LIB.glob('*.py'), STOCK, *(BASE / 'lib').glob('*.py'), BASE / 'bin' / STOCK.name]
    require({str(p): sha256(p.read_bytes()).hexdigest() for p in sources} == pins)
    require({p.name for p in LIB.glob('*.py')} == {p.name for p in (BASE / 'lib').iterdir()})
    require(Path('/etc/omamobile/device-komodo').is_file())
    sys.path.insert(0, str(BASE / 'lib'))
    import paths, service, bringup
    require(hasattr(bringup, 'choose_slot') and hasattr(service.Service, 'confirm_power'))
    text = CFG.read_text()
    conf = configparser.ConfigParser(interpolation=None)
    conf.read_string(text)
    # Explicit user settings take priority.
    if not conf.has_option('control', 'confirm_radio_off'):
        lines = text.splitlines(keepends=True)
        pos, = (i for i, line in enumerate(lines) if line.strip() == '[control]')
        lines.insert(pos + 1, 'confirm_radio_off = yes\n')
        text = ''.join(lines)
    expected = paths.config(CFG)
    if not expected.has_option('control', 'confirm_radio_off'):
        expected['control']['confirm_radio_off'] = 'yes'
    return text, expected


def main():
    os.umask(0o077)
    if sys.argv[1:] == ['--check']:
        text, expected = verify()
        from tempfile import NamedTemporaryFile
        import paths
        with NamedTemporaryFile('w') as f:
            f.write(text)
            f.flush()
            require(paths.config(f.name) == expected)
        print('Komodo overlay matches, eSIM included')
        return
    require(not sys.argv[1:] and os.environ.get('INVOCATION_ID') and os.environ.get('NOTIFY_SOCKET'))
    Path('/run/komodo-063-started').touch(exist_ok=False)
    try:
        text, expected = verify()
        with TEMP.open('x') as out:
            out.write(text)
        import paths
        require(paths.config(TEMP) == expected)
        print('Komodo sitd local 0.3.63 with existing eSIM support', flush=True)
        os.execve(sys.executable, [sys.executable, '-IB', str(BASE / 'bin' / STOCK.name),
                                  '--bringup'], dict(os.environ, OMAMOBILE_SIT_CONFIG=str(TEMP)))
    except Exception:
        print('Komodo overlay not started, using installed sitd', flush=True)
    os.execv(STOCK, [str(STOCK), '--bringup'])


if __name__ == '__main__':
    main()
