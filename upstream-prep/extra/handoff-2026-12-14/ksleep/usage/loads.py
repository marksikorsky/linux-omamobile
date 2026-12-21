#!/usr/bin/python3
"""Bounded rail and battery comparisons on the installed Komodo #8."""
from pathlib import Path
import fcntl, hashlib, json, os, signal, subprocess, sys, time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import run as u
METER=HERE.parent/"komodo_meter.ko"
READOUT=Path("/sys/module/komodo_meter/parameters/sample")
MINE=u.RUN/"rail.owner"
WIFI=u.RUN/"wifi.owner"
HASH="9fd7f9b7549658aef3d2edc911b192ffa06d6d6112dd42903fb2e456c1a24bdf"
locks=[]

def release():
    if MINE.is_file() and MINE.read_text()==os.environ["INVOCATION_ID"]:
        if READOUT.exists(): subprocess.run(["rmmod","komodo_meter"],check=True,timeout=5)
        MINE.unlink()

def wifi(option=None):
    cmd=["iw","dev","wlp1s0"]
    if option:
        subprocess.run(cmd+["set","power_save",option],check=True,timeout=4)
    mode=subprocess.check_output(cmd+["get","power_save"],text=True,timeout=3).strip()
    u.require(mode in ("Power save: on","Power save: off") and (not option or mode.endswith(option)),
              "wireless policy readback")
    return mode.split()[-1]

def wifi_restore():
    if WIFI.is_file() and WIFI.read_text()==os.environ["INVOCATION_ID"]:
        if wifi()!="off": wifi("off")
        WIFI.unlink()

def guard(owner,lit):
    u.guards(owner,lit)
    u.require(u.read(u.DRM)==("On" if lit else "Off") and int(u.read(u.MIF))==(u.STOCK if lit else u.LOW)
              and u.stats()["flip_timeouts"]==owner["miss"],"DPMS/MIF changed")
    u.cameras_idle()

def wait(owner,lit,seconds):
    end=time.monotonic()+seconds
    while True:
        guard(owner,lit)
        dt=end-time.monotonic()
        if dt<=0: return
        time.sleep(min(dt,.9))

def measure(owner,lit,mode,duration):
    guard(owner,lit)
    u.require(not READOUT.exists(),"meter busy")
    with MINE.open("x") as f: f.write(os.environ["INVOCATION_ID"])
    try:
        subprocess.run(["insmod",str(METER),mode+"=1"],check=True,timeout=5)
        wait(owner,lit,1)
        READOUT.read_text()
        before=u.stats()
        q=u.qread()
        t=time.monotonic()
        wait(owner,lit,duration)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        lines=READOUT.read_text().splitlines()
        after=u.stats()
        assert len(lines)==2 and ticks>0
        u.emit(lit=lit,mode=mode,sec=round(dt,3),ticks=ticks,mA=round(ticks*9000/65536/dt,2),
               volts=round(int(u.read(u.BATTERY+"voltage_now"))/1e6,3),
               frames=after["frame_done"]-before["frame_done"],flips=after["flips"]-before["flips"],raw=lines)
    finally:
        release()

def main():
    os.chdir(HERE.parent)
    u.require(os.getenv("INVOCATION_ID") and os.uname().version.startswith("#11 ") and
              hashlib.sha256(METER.read_bytes()).hexdigest()==HASH,"unsupported build")
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    u.alarm_free()
    u.battery()
    u.cameras_idle()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    u.require(u.locked() and not u.ARM.exists() and not MINE.exists() and not READOUT.exists()
              and u.read(u.touch_dir()+"actions")=="spi0.0" and u.read(u.GAUGE+"name")=="max77779-fg" and
              Path(u.GAUGE+"of_node/shunt-resistor-micro-ohms").read_bytes()==(2000).to_bytes(4,"big"),"preflight")
    owner=dict(initial="Off",inputs=u.mark(),level=u.read(u.LIGHT),miss=u.stats()["flip_timeouts"],unit=os.environ["INVOCATION_ID"])
    guard(owner,False)
    with u.ARM.open("x") as f: json.dump(owner,f)
    u.emit(start=owner["initial"],brightness=owner["level"],timeouts=owner["miss"])
    wireless=sys.argv[1:]==["--wireless"]
    if wireless:
        u.require(wifi()=="off" and not WIFI.exists(),"wireless already configured")
        with WIFI.open("x") as f: f.write(os.environ["INVOCATION_ID"])
    else:
        for mode in ("external","awake"): measure(owner,False,mode,16)
    guard(owner,False)
    u.dpms("enable")
    time.sleep(1.6)
    if wireless:
        for option in ("off","on","on","off"):
            guard(owner,True)
            if wifi()!=option: wifi(option)
            u.emit(wifi=wifi())
            measure(owner,True,"external",15)
            u.require(wifi()==option and u.read("/sys/class/net/wlp1s0/operstate")=="up","wireless changed")
    else:
        for mode in ("awake","external"): measure(owner,True,mode,16)

if __name__=="__main__":
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(s,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally:
        try: release()
        finally:
            try: wifi_restore()
            finally: u.restore()
