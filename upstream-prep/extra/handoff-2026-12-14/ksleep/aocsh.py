#!/usr/bin/python3
# Send one text line to the AoC debug console and print what comes back.
import os, select, sys, time
fd = os.open("/dev/acd-debug", os.O_RDWR | os.O_NONBLOCK)
os.write(fd, (" ".join(sys.argv[1:]) + "\n").encode())
end = time.time() + 2.0; out = b""
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 0.5)
    if not r:
        if out: break
        continue
    try: out += os.read(fd, 4096)
    except BlockingIOError: pass
sys.stdout.write(out.decode("ascii", "replace"))
