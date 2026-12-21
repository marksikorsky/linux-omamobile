#!/usr/bin/python3
"""Komodo #8, lease low MIF only when an illuminated frame stays still."""
import fcntl
import os
from pathlib import Path
import signal
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import adaptive as a

a.MODULE=HERE/"komodo_mif.ko"
a.ARM=Path("/run/komodo-mif/owner")
DC=Path("/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats")
BUS=Path("/sys/module/clk_acpm/parameters/int_khz")
STOP=False

def stop(*_):
    global STOP
    STOP=True

def stats():
    return {k:int(v,0) for k,v in (s.split() for s in a.read(DC).splitlines())}

def attempt(locks,policy,miss):
    held=[]
    try:
        for f in locks:
            try: fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError: return None
            held.append(f)
        if Path("/sys/module/zuma_sleep").exists() or a.read(a.DRM)!="On":
            return None
        s=stats()
        a.need(s["flip_timeouts"]==miss,"display timeout")
        if s["trigger_masked"] or s["refresh_hz"]!=60 or a.read(BUS)!="356000":
            return None
        policy=policy or a.Adaptive()
        policy.step(s)
        return policy
    finally:
        for f in held: fcntl.flock(f,fcntl.LOCK_UN)

def main():
    a.need(os.geteuid()==0 and os.uname().release=="7.3.0-rc6-omamobile-komodo+" and
           os.uname().version.startswith("#8 SMP PREEMPT Tue Dec 15 00:30:32 UTC 2026")
           and a.read(Path("/sys/kernel/irq/60/actions"))=="spi0.0","wrong kernel or board")
    locks=[open("/run/"+name+".lock","a") for name in ("komodo-blank","zuma-test")]
    policy=None
    miss=stats()["flip_timeouts"]
    a.load()
    print("MIF idle policy ready",flush=True)
    while not STOP:
        if a.read(a.DRM)=="On":
            active=attempt(locks,policy,miss)
            if active is None and policy is not None: a.cancel()
            policy=active
            time.sleep(.5)
        else:
            if policy is not None:
                a.cancel()
                policy=None
            time.sleep(1.2)
    print(a.counters(),flush=True)

if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,stop)
    try:
        if sys.argv[1:]!=["--stop"]: main()
    finally:
        a.unload()
