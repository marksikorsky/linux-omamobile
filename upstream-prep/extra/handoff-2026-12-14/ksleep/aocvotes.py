#!/usr/bin/python3
import os, select, struct, sys, time
fd = os.open("/dev/acd-control", os.O_RDWR | os.O_NONBLOCK)
c = 0
def ask(cid, body):
    global c
    c = (c + 1) & 0xff
    os.write(fd, struct.pack("<BBHHh", 0, c, 8 + len(body), cid, 0) + body)
    r, _, _ = select.select([fd], [], [], 0.5)
    return os.read(fd, 4096) if r else None
n = struct.unpack_from("<I", ask(208, struct.pack("<I", 0)), 8)[0]
print("clients", n)
seen = 0
for mode in ("seq", "core"):
    for core in (range(1) if mode == "seq" else range(0, 6)):
        for app in range(0, 64 if mode == "core" else n):
            body = struct.pack("<QQIIIBBB", 0, 0, 0, 0, 0, core if mode == "core" else 0xff, app if mode == "core" else 0xff, 0)
            r = ask(209, body)
            if not r: continue
            last, total, v, tv, onv, rc, ra, valid = struct.unpack_from("<QQIIIBBB", r, 8)
            if valid or v or tv:
                seen += 1
                print("%s q(%d,%d) -> core %d app %d valid %d: votes now %d, total %d, on-votes %d, on %d ms, last on %d ms" % (mode, core, app, rc, ra, valid, v, tv, onv, total // 1000, last // 1000000))
    if seen: break
print("entries", seen)
