"""Isolate the incremental cost of sending identical black frames on Komodo #8.
Not a reading benchmark. Preserve the normal brightness and the same black pixels.
"""
from pathlib import Path
import fcntl, hashlib, json, os, signal, subprocess, sys, time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import run as u, loads as m, adaptive as a

MODE=Path("/sys/module/gs_decon/parameters/screen_off")
locks=[]

def check(owner,lit=False):
    u.guards(owner,lit)
    u.cameras_idle()
    s=u.stats()
    u.require(u.read(u.DRM)==("On" if lit else "Off") and u.read(u.LIGHT)==owner["level"]
              and s["refresh_hz"]==60 and s["flip_timeouts"]==owner["miss"]
              and s["flips_late"]==owner["late"] and not s["panel_asleep"]
              and u.read(MODE) in ("0","1"),"transition guard")
    return s

def set_mode(n):
    if u.read(MODE)!=str(n):
        u.require(u.read(MODE) in ("0","1"),"other panel policy")
        u.write(MODE,str(n))
    u.require(u.read(MODE)==str(n),"mode readback")

def wait(owner,seconds,lit=False):
    end=time.monotonic()+seconds
    while True:
        check(owner,lit)
        left=end-time.monotonic()
        if left<=0: return
        time.sleep(min(.8,left))

def transition(owner,n):
    check(owner)
    u.require(u.locked() and u.read(u.MIF)=="421000","need normal idle")
    u.dpms("enable")
    time.sleep(.55)
    first=check(owner,True)
    wait(owner,1.1,True)
    last=check(owner,True)
    u.require(last["frame_done"]-first["frame_done"]>55 and not last["trigger_masked"]
              and u.read(u.MIF)=="2028000","bad wake")
    set_mode(n)
    check(owner,True)
    u.dpms("disable")
    time.sleep(.7)
    wait(owner,1.2)
    u.require(check(owner)["trigger_masked"]==n and u.read(u.MIF)=="421000","bad blank")
    # screen_off is latched on each off transition. Do not alter future ones.
    set_mode(1)

def main():
    os.chdir(u.BASE.parent)
    mode=sys.argv[1]
    u.require(mode in ("awake","external") and sys.argv[2] in ("1001","0110"),"invalid plan")
    u.require(os.geteuid()==0 and os.getenv("INVOCATION_ID") and os.uname().version.startswith("#11 ")
              and u.read(MODE)=="1" and u.read(u.DRM)=="Off" and u.locked()
              and u.read(u.MIF)=="421000" and u.stats()["trigger_masked"]==1 and a.PARAM.exists()
              and not u.ARM.exists() and not m.MINE.exists() and not m.READOUT.exists()
              and hashlib.sha256(m.METER.read_bytes()).hexdigest()==m.HASH,"preflight")
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    u.alarm_free()
    u.reports.check_wifi()
    u.cameras_idle()
    u.battery()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    owner=dict(initial="Off",inputs=u.mark(),level=u.read(u.LIGHT),miss=u.stats()["flip_timeouts"],
               late=u.stats()["flips_late"],unit=os.environ["INVOCATION_ID"],meters=mode,black=True)
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    with u.ARM.open("x") as f: json.dump(owner,f)
    u.emit(level=owner["level"],miss=owner["miss"],plan=sys.argv[2],mode=mode)
    with m.MINE.open("x") as f: f.write(owner["unit"])
    subprocess.run(["insmod",str(m.METER),mode+"=1"],check=True,timeout=5)
    for char in sys.argv[2]:
        n=int(char)
        transition(owner,n)
        u.rate(546000)
        wait(owner,1.2)
        s=check(owner)
        u.require(s["trigger_masked"]==n and u.read(u.MIF)=="546000","pre-sample")
        m.READOUT.read_text()
        q=u.qread()
        t=time.monotonic()
        wait(owner,17)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        raw=m.READOUT.read_text().splitlines()
        e=check(owner)
        fps=(e["frame_done"]-s["frame_done"])/dt
        u.require(e["trigger_masked"]==n and u.read(u.MIF)=="546000" and len(raw)==2 and ticks>0
                  and (fps==0 if n else 58<fps<62) and s["flips"]==e["flips"],"unstable control")
        u.emit(paused=bool(n),seconds=round(dt,4),ticks=ticks,mA=round(ticks*9000/65536/dt,2),
               fps=round(fps,2),volts=round(int(u.read(u.BATTERY+"voltage_now"))/1e6,3),raw=raw)
        u.rate(u.LOW)
    u.emit(complete=True)

def restore():
    if not u.ARM.is_file(): return
    owner=json.loads(u.ARM.read_text())
    if not owner.get("black") or owner["unit"]!=os.getenv("INVOCATION_ID"): return
    try:
        set_mode(1)
        if u.read(u.DRM)=="Off" and not u.stats()["trigger_masked"] and u.mark()==owner["inputs"]:
            u.rate(u.LOW)
            if u.locked():
                u.dpms("enable")
                time.sleep(1.5)
                if u.mark()==owner["inputs"]:
                    u.dpms("disable")
                    time.sleep(.8)
    finally:
        u.restore()
        u.emit(screen_off=u.read(MODE),masked=u.stats()["trigger_masked"])

if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally: restore()
