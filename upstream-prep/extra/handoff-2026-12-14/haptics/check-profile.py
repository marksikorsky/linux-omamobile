#!/usr/bin/env python3
"""Check the Komodo WMFW/WMDR headers and controls without executing DSP code."""
from pathlib import Path
from hashlib import sha256
from struct import unpack_from
import re
import sys

if not __debug__:
    raise SystemExit('Assertions required')
out = Path(sys.argv[1])
driver = (out/'cs40l26-vibra.c').read_text()
i2c = (out/'i2c-exynos5.c').read_text()


def file_bytes(name, expected):
    data = (out/name).read_bytes()
    assert sha256(data).hexdigest() == expected, name
    return data


def field(data, pos, width):
    length = int.from_bytes(data[pos:pos+width], 'little')
    end = pos+width+length
    assert end <= len(data)
    return data[pos+width:end], (end+3)&~3


def parse_controls(data):
    alg, = unpack_from('<I',data)
    _, pos = field(data,4,1)
    _, pos = field(data,pos,2)
    count, = unpack_from('<I',data,pos)
    pos += 4
    for _ in range(count):
        _, kind, size = unpack_from('<HHI',data,pos)
        name, end = field(data,pos+8,1)
        assert end <= pos+8+size
        if kind == 5:  # WMFW_ADSP2_XM
            yield alg, name
        pos += 8+size
    assert pos == len(data)


def parse_ids(data):
    # Halo packed XM stores four 24-bit words in three big-endian registers.
    assert len(data)%12 == 0
    raw = b''.join(data[i:i+4][::-1] for i in range(0,len(data),4))
    words = [int.from_bytes(raw[i:i+3],'little') for i in range(0,len(raw),3)]
    fw,version,count = words[3],words[4],words[9]
    end = 10+count*6
    assert words[end] == 0xbedead
    algs = {words[i]:words[i:i+6] for i in range(10,end,6)}
    assert len(algs) == count and fw not in algs
    return fw, {fw:(fw,version,*words[5:9]), **algs}


def firmware(data):
    magic,pos,_,core,fmt = unpack_from('<4sIHBB',data)
    assert (magic,pos,core,fmt) == (b'WMFW',40,4,3)
    ids,controls,blocks = [],[],[]
    while pos < len(data):
        header,size = unpack_from('<II',data,pos)
        kind,offset = header>>24, header&0xffffff
        body = data[pos+8:pos+8+size]
        assert len(body) == size
        if kind == 0xf2:
            controls.extend(parse_controls(body))
        elif kind in [5,6,0x10,0x11,0x12]:
            blocks.append(size)
            if kind == 0x11 and offset == 0:
                ids.append(parse_ids(body))
        else:
            assert kind == 0xff
        pos += 8+size
    (fw,algs), = ids
    assert fw == 0x1800d4 and algs[fw][1] == 0x070251
    calls = re.findall(r'cs40l26_(?:find_ctl|ctl_write|ctl_read|ctl_reg)\(cs40l26, "([A-Z0-9_]+)",\s*(dsp->fw_id|CS40L26_\w+_ALGO)',driver)
    assert len(calls) == 10 and 'GENMASK(15, 0)' in driver
    for name, symbol in calls:
        target = fw if symbol == 'dsp->fw_id' else int(re.search(
            r'#define\s+'+symbol+r'\s+(0x[0-9a-f]+)',driver)[1],16)
        matches = [a for a,c in controls if (a&65535)==(target&65535) and c==name.encode()]
        assert len(matches) == 1 and matches[0] in algs, (symbol,name)
    print('WMFW Halo v3,',len(algs)-1,'algorithms, all',len(calls),'driver controls identified in XM')
    return algs,max(blocks)


def coefficients(data,algs):
    magic,pos = unpack_from('<4sI',data)
    assert magic == b'WMDR' and pos == 16
    mismatches = []
    while pos < len(data):
        offset,kind,alg,rev,_,size = unpack_from('<HHIIII',data,pos)
        if kind==5:
            assert alg in algs and offset+size <= 4*algs[alg][3]
            if rev>>8 != algs[alg][1]:
                mismatches.append((alg,rev>>8,algs[alg][1]))
        else:
            assert kind == 0xfe00
        pos += 20+((size+3)&~3)
    assert pos == len(data)
    assert mismatches == [(0x400bd,0x030605,0x030802)], mismatches
    print('Optional WMDR: VIBEGEN coefficients 3.6.5 vs 3.8.2 in RAM firmware. Exclude from first test.')


wmfw = file_bytes('cs40l26.wmfw','73eb7b0f95dbd826e759d525e1ad37744b560b2e9665e586db44b694dd615d5b')
algs,block = firmware(wmfw)
coefficients(file_bytes('cs40l26.bin','c00be6e0568755a4482b55379c9d31b9bf938c925ebfdcdbabbed1da39bbf3a6'),algs)
assert block == 19940
assert 'msgs->len * 9 * MSEC_PER_SEC' in i2c and 'timeout = EXYNOS5_I2C_TIMEOUT +' in i2c
assert re.search(r'#define EXYNOS5_I2C_TIMEOUT\s+\(msecs_to_jiffies\(100\)\)',i2c)
ms = ((block+4)*9*1000+949999)//950000
print(f'Largest firmware block {block} bytes, nominal transfer allowance {100+ms} ms if sent whole')
