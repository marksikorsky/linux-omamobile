#!/usr/bin/python3
# Ask the AoC firmware about itself: memory votes, power manager, core power.
import os, select, struct, sys, time

cntr = 0
def hdr(cid, total):
    global cntr
    cntr = (cntr + 1) & 0xff
    return struct.pack('<BBHHh', 0, cntr, total, cid, 0)

def xfer(dev, payload, wait=1.0, many=False):
    fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
    out = []
    try:
        os.write(fd, payload)
        end = time.time() + wait
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], max(0, end - time.time()))
            if not r:
                break
            try:
                out.append(os.read(fd, 4096))
            except BlockingIOError:
                continue
            if not many:
                break
    finally:
        os.close(fd)
    return out

def votes():
    r = xfer('/dev/acd-control', hdr(208, 12) + struct.pack('<I', 0))
    if not r:
        print('no answer to the count'); return
    n = struct.unpack_from('<I', r[0], 8)[0]
    print('memory vote clients:', n, 'reply', struct.unpack_from('<h', r[0], 6)[0])
    for i in range(min(n, 64)):
        body = struct.pack('<QQIIIBBB', 0, 0, 0, 0, 0, 0, i, 0)
        r = xfer('/dev/acd-control', hdr(209, 8 + len(body)) + body)
        if not r:
            print(i, 'no answer'); continue
        last, total, v, tv, onv, core, app, valid = struct.unpack_from('<QQIIIBBB', r[0], 8)
        print('  #%d core %d app %d valid %d: votes now %d, total %d, on-votes %d, on for %d ms, last on at %d ms'
              % (i, core, app, valid, v, tv, onv, total // 1000, last // 1000000))

def dbg(cid, core, extra=b''):
    body = struct.pack('<i', core) + extra
    r = xfer('/dev/acd-debug', hdr(cid, 8 + len(body)) + body, wait=1.5, many=True)
    for m in r:
        print('  reply %d bytes: %s' % (len(m), m[:64].hex()))

what = sys.argv[1] if len(sys.argv) > 1 else 'votes'
if what == 'votes':
    votes()
elif what == 'powerman':
    for core in ([int(sys.argv[2])] if len(sys.argv) > 2 else [0, 1, 2, 3]):
        print('powerman core', core); dbg(30, core, bytes([0, 0, 0, 0, 0, 0, 1]))
elif what == 'cmd':
    dbg(int(sys.argv[2], 0), int(sys.argv[3]))
