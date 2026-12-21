"""Run the local roaming fix only with the exact installed service it was tested against."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

DIR = Path(__file__).resolve().parent
STOCK = Path('/usr/bin/omamobile-sit-data')
LIB = Path('/usr/lib/omamobile-sit')


def selected():
    pins = json.loads((DIR / 'pins.json').read_text())
    files = [STOCK, DIR / 'data_network.py', *[LIB / name for name in
             ('data_network.py', 'data_call.py', 'cp.py', 'paths.py')]]
    if {str(f): sha256(f.read_bytes()).hexdigest() for f in files} != pins:
        raise ValueError('package or overlay changed')
    sys.path[:0] = [str(DIR), str(LIB)]
    import data_network
    if Path(data_network.__file__).resolve() != DIR / 'data_network.py':
        raise ValueError('different entry point')
    return data_network


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        selected()
        print('Komodo data service overlay verified')
    elif not sys.argv[1:] and os.environ.get('INVOCATION_ID'):
        try:
            service = selected()
        except Exception:
            print('Data overlay unavailable, using installed service', flush=True)
            os.execv(STOCK, [str(STOCK)])
        service.main()
    else:
        sys.exit(64)
