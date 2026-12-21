"""Bounded schedutil comparison on a still lock screen with MIF service."""
from pathlib import Path
import fcntl, json, os, signal, subprocess, sys, time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import run as u
import adaptive as a

ROOT=Path("/sys/devices/system/cpu/cpufreq")
RATE=ROOT/"schedutil/rate_limit_us"
DEFAULT="1500"
TRIAL="8000"
locks=[]

def snapshot():
    data=[]
    for i in (0,4,7):
        stats=ROOT/f"policy{i}"/"stats"
        trans=int(u.read(stats/"total_trans"))
        opp=dict(tuple(map(int,row.split())) for row in u.read(stats/"time_in_state").splitlines())
        data.append((trans,opp))
    return data

def delta(x,y,sec):
    rows=[]
    for (t,p),(t1,p1) in zip(x,y):
        d={k:v-p[k] for k,v in p1.items()}
        u.require(t1>=t and min(d.values())>=0 and sum(d.values())>0,"cpufreq counters")
        rows.append([round((t1-t)/sec,2),int(sum(k*v for k,v in d.items())/sum(d.values()))])
    return rows

def wait(owner,n):
    until=time.monotonic()+n
    while True:
        u.guards(owner)
        left=until-time.monotonic()
        if left<=0: return
        time.sleep(min(left,.8))

def main():
    os.chdir(u.BASE.parent)
    u.require(os.getenv("INVOCATION_ID") and os.uname().version.startswith("#11 ") and a.PARAM.exists()
              and u.read(RATE)==DEFAULT and not u.ARM.exists() and u.read(u.DRM)=="Off" and u.locked()
              and u.read(u.MIF)=="421000","not in normal screen-off state")
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_SH|fcntl.LOCK_NB)
    u.alarm_free()
    u.reports.check_wifi()
    u.cameras_idle()
    u.battery()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    owner=dict(initial="Off",inputs=u.mark(),level=u.read(u.LIGHT),miss=u.stats()["flip_timeouts"],
               unit=os.environ["INVOCATION_ID"],sched_trial=True)
    with u.ARM.open("x") as f: json.dump(owner,f)
    u.emit(level=owner["level"],miss=owner["miss"])
    u.dpms("enable")
    time.sleep(1.6)
    wait(owner,3)
    for limit in [DEFAULT,TRIAL,TRIAL,DEFAULT]:
        u.guards(owner)
        u.require(u.read(RATE) in (DEFAULT,TRIAL),"foreign schedutil policy")
        if u.read(RATE)!=limit: u.write(RATE,limit)
        wait(owner,2)
        u.require(u.read(RATE)==limit,"schedutil readback")
        s=u.stats()
        r=u.read(u.MIF)
        x=snapshot()
        q=u.qread()
        t=time.monotonic()
        wait(owner,20)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        y=snapshot()
        end=u.stats()
        fps=(end["frame_done"]-s["frame_done"])/dt
        u.require(58<fps<62 and ticks>0 and u.read(RATE)==limit and not a.counters()["errors"],"measurement")
        u.emit(limit=limit,seconds=round(dt,4),ticks=ticks,mA=round(ticks*9000/65536/dt,2),
               cpu=delta(x,y,dt),start=r,end=u.read(u.MIF),fps=round(fps,2),flips=end["flips"]-s["flips"])
    u.emit(complete=True)

def restore():
    if not u.ARM.is_file(): return
    owner=json.loads(u.ARM.read_text())
    if not owner.get("sched_trial") or owner["unit"]!=os.getenv("INVOCATION_ID"): return
    try:
        if u.read(RATE)==TRIAL: u.write(RATE,DEFAULT)
        u.emit(sched_restored=u.read(RATE))
    finally:
        u.restore()

if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally:
        restore()
