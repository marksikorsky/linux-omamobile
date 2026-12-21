"""Test the actual policy through systemd while the lock screen is lit."""
import fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import run as u
import adaptive as a

unit="komodo-mif.service"
def action(op):
    subprocess.run(["systemctl",op,unit],check=True,timeout=12)

def wait(owner,sec):
    until=time.monotonic()+sec
    while True:
        u.guards(owner)
        left=until-time.monotonic()
        if left<=0: return
        time.sleep(min(left,.7))

def main():
    os.chdir(u.BASE.parent)
    u.require(os.getenv("INVOCATION_ID") and not a.PARAM.exists() and not u.ARM.exists()
              and u.read(u.DRM)=="Off" and u.locked() and u.read(u.MIF)=="421000","not idle")
    locks=[]
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_SH|fcntl.LOCK_NB)
    u.alarm_free()
    u.reports.check_wifi()
    u.cameras_idle()
    u.battery()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    owner=dict(initial="Off",inputs=u.mark(),level=u.read(u.LIGHT),miss=u.stats()["flip_timeouts"],
               unit=os.environ["INVOCATION_ID"])
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    with u.ARM.open("x") as f: json.dump(owner,f)
    u.emit(level=owner["level"],miss=owner["miss"])
    u.dpms("enable")
    time.sleep(1.6)
    wait(owner,.5)
    for phase in "ABBA":
        if phase=="B" and not a.PARAM.exists(): action("start")
        if phase=="A" and a.PARAM.exists(): action("stop")
        wait(owner,3)
        if phase=="B":
            action("is-active")
            u.require(a.PARAM.exists() and a.read(a.PARAM/"listening")=="Y","missing listener")
        else: u.require(not a.PARAM.exists() and u.read(u.MIF)=="2028000","bad restore")
        r0=u.stats()
        f0=u.read(u.MIF)
        q=u.qread()
        t=time.monotonic()
        wait(owner,18)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        r1=u.stats()
        fps=(r1["frame_done"]-r0["frame_done"])/dt
        u.require(ticks>0 and 58<fps<62,"display or gauge")
        u.emit(phase=phase,start=f0,end=u.read(u.MIF),ticks=ticks,seconds=round(dt,4),
               mA=round(ticks*9000/65536/dt,2),fps=round(fps,2),flips=r1["flips"]-r0["flips"],
               counts=a.counters() if phase=="B" else {})
    u.emit(complete=True)
if __name__=="__main__":
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(s,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally:
        if u.ARM.is_file() and json.loads(u.ARM.read_text())["unit"]==os.environ["INVOCATION_ID"]:
            try: action("stop")
            finally: u.restore()
