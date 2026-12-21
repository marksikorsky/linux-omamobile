#!/usr/bin/env python3
"""Read factory NFC metadata offline and compare the three board-specific settings."""
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile, ZIP_STORED

if not __debug__:
    raise SystemExit("Assertions required")


def extract(zip_path, out):
    with ZipFile(zip_path) as factory:
        nested, = (i for i in factory.infolist() if Path(i.filename).match('image-komodo-*.zip'))
        assert nested.compress_type == ZIP_STORED
        with factory.open(nested) as stream, ZipFile(stream) as images:
            vendor = images.getinfo('vendor.img')
            assert 0 < vendor.file_size < 1500*1024*1024
            with images.open(vendor) as src, out.open('xb') as dest:
                while chunk := src.read(1024*1024):
                    dest.write(chunk)


def read(command):
    return subprocess.run(['debugfs','-R',command,'/out/vendor.img'],
                          capture_output=True,check=True,text=True).stdout


def decode(data):
    count, payload = data[0], data[1:]
    values = {}
    for _ in range(count):
        assert len(payload)>=2
        tag, length = payload[:2]
        assert tag not in values and length and len(payload)>=2+length
        values[tag] = payload[2:2+length]
        payload = payload[2+length:]
    assert not payload
    return values


def compare(stock,driver):
    board = decode(stock)
    linux = decode(driver)
    assert set(board) == {0xa1,0xa2,0x80}
    assert set(linux) == set(board) | {0}
    assert all(linux[k] == v for k,v in board.items())
    assert linux[0] == (500).to_bytes(2,'little')


def check():
    config = read('cat /etc/libnfc-hal-st.conf')
    assert 'NCI_HAL_MODULE="nfc_nci.st21nfc.default"' in config
    for key, name in [('BIN','st54l_fw.bin'),('CONF','st54l_conf.bin')]:
        assert f'STNFC_FW_{key}_NAME="/{name}"' in config
        assert 'Type: regular' in read('stat /firmware/'+name)
    assert 'INfc/default' in read('cat /etc/vintf/manifest/nfc-service-default.xml')
    prop, = re.findall(r'^CORE_CONF_PROP\s*=\s*\{([^}]*)\}',config,re.M)
    raw = bytes(int(item.strip(),16) for item in prop.split(',') if item.strip())
    assert raw[:2] == bytes([0x20,2]) and raw[2] == len(raw)-3
    text = Path('/out/core.c').read_text()
    conf, = re.findall(r'const u8 st54l_conf\[\] = \{([^}]*)\}',text)
    conf = re.sub(r'/\*.*?\*/', '', conf,flags=re.S)
    linux = bytes(int(v.strip(),0) for v in conf.split(',') if v.strip())
    compare(raw[3:],linux)
    for i in range(len(linux)):
        mutated = bytearray(linux)
        mutated[i] ^= 1
        try:
            compare(raw[3:],bytes(mutated))
        except AssertionError:
            continue
        raise AssertionError(('accepted a corrupt field',i))
    print(f'ST54L profile and firmware names OK, 3/3 factory parameters match, {len(linux)} corruptions rejected')


if __name__ == '__main__':
    if len(sys.argv) == 3:
        extract(sys.argv[1],Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        check()
    else:
        raise SystemExit('Use a factory ZIP path and an empty output path for extraction')
