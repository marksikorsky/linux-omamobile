"""Opt-in test for #11 or the #8 boot-local driver. Leave DRM master alone."""
import fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import run as u
import adaptive as a

u.DECON="/sys/bus/platform/devices/19470000.display-controller/stats"
SWITCH=Path(u.DECON).with_name("idle_scanout")
LAB=Path("/sys/module/komodo_scan/parameters")
def kernel_ok():
    name=SWITCH.with_name("driver").resolve().name
    if os.uname().version=="#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026":
        return name=="gs-decon-lab" and u.read(LAB/"screen_off")=="1" and u.read(LAB/"max_refresh")=="60"
    return name=="gs-decon" and os.uname().version=="#11 SMP PREEMPT Tue Dec 15 21:54:11 UTC 2026"
locks=[]

def check(owner):
    u.guards(owner,False)
    u.cameras_idle()
    s=u.stats()
    u.require(u.read(u.LIGHT)==owner["level"] and s["refresh_hz"]==60
              and s["flip_timeouts"]==owner["miss"] and s["flips_late"]==owner["late"]
              and not s["panel_asleep"],"unexpected display state")
    return s

def wait(owner,sec,lit):
    until=time.monotonic()+sec
    while True:
        check(owner)
        u.require(u.read(u.DRM)==("On" if lit else "Off"),"DPMS changed")
        left=until-time.monotonic()
        if left<=0: return
        time.sleep(min(left,.5))

def change(on):
    u.write(SWITCH,str(int(on)))
    u.require(u.read(SWITCH)==str(int(on)),"idle_scanout readback")

def ensure_awake(owner):
    change(False)
    wait(owner,.2,True)
    s=check(owner)
    wait(owner,.6,True)
    t=check(owner)
    u.require(not t["trigger_masked"] and t["frame_done"]-s["frame_done"]>=30,
              "continuous scanout did not resume")

def ensure_blank(owner):
    # The installed idle daemon polls every second. Verify convergence
    # instead of using a fixed delay that races its next iteration.
    started=time.monotonic()
    rates=[]
    while u.read(u.DRM)=="On" and time.monotonic()-started<2:
        check(owner)
        time.sleep(.05)
    u.require(u.read(u.DRM)=="Off","DPMS off was not committed")
    u.emit(dpms_wait_ms=round((time.monotonic()-started)*1000))
    while time.monotonic()-started<3.2:
        wait(owner,.15,False)
        rate=int(u.read(u.MIF))
        if not rates or rate!=rates[-1]: rates.append(rate)
        if rate==u.LOW and check(owner)["trigger_masked"]:
            wait(owner,.4,False)
            if int(u.read(u.MIF))==u.LOW and check(owner)["trigger_masked"]:
                u.emit(blank_ms=round((time.monotonic()-started)*1000),rates=rates)
                return
    raise RuntimeError(f"bad blanking, MIF {rates}, mask {check(owner)['trigger_masked']}")

def motion(owner,reverse,pulse=False):
    # Local transient compositor overlay. No input injection or unlock.
    for idle in (reverse,not reverse,not reverse,reverse):
        check(owner)
        u.require(u.locked() and u.read(u.DRM)=="Off","need blank locked display")
        change(idle)
        u.dpms("enable")
        time.sleep(1)
        wait(owner,3.5,True)
        for _ in range(2):
            wait(owner,1,True)
            for attempt in range(19):
                s=check(owner)
                if s["trigger_masked"]==int(idle) and u.read(u.MIF)=="546000": break
                wait(owner,.25,True)
            else: raise RuntimeError(f"not settled, MIF {u.read(u.MIF)}, mask {s['trigger_masked']}")
            u.require(u.locked(),"lock changed")
            s=check(owner)
            u.require(s["trigger_masked"]==int(idle) and u.read(u.MIF)=="546000","late change")
            t=time.monotonic()
            if pulse:
                (a.PARAM/"pulse").write_text("1\n")
            proc=subprocess.Popen(["hyprctl","-i","0","notify","-1","1300",
                                   "rgb(579eca)","Тест экрана · 60 Гц"],
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,**u.as_user)
            try:
                resume=flip=done=None
                while time.monotonic()-t<.28:
                    now=u.stats()
                    ms=round((time.monotonic()-t)*1e3,2)
                    if resume is None and not now["trigger_masked"]: resume=ms
                    if flip is None and now["flips"]>s["flips"]:
                        flip=ms
                        target=now["frame_start"]
                    if flip is not None and now["frame_done"]>=target:
                        done=ms
                        break
                    time.sleep(.001)
                u.require(proc.wait(timeout=2)==0,"overlay command")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=2)
            wait(owner,max(0,1.15-(time.monotonic()-t)),True)
            e=check(owner)
            dt=time.monotonic()-t
            u.emit(idle=idle,pulse=pulse,resume_ms=resume,flip_ms=flip,done_ms=done,
                   transfers=e["frame_done"]-s["frame_done"],seconds=round(dt,4),
                   flips=e["flips"]-s["flips"],late=e["flips_late"]-s["flips_late"],
                   max_us=e["flip_latency_us_max"])
            u.require(done is not None and e["flips"]-s["flips"]>=3,
                      "no verified motion on lock screen")
            wait(owner,3.1,True)
        ensure_awake(owner)
        u.dpms("disable")
        ensure_blank(owner)
    u.emit(complete=True)

def main():
    os.chdir(u.BASE.parent)
    moving=sys.argv[1:] in (["--motion"],["--motion","--pulse"])
    u.require(os.geteuid()==0 and os.getenv("INVOCATION_ID")
              and os.uname().release=="7.3.0-rc6-omamobile-komodo+" and kernel_ok()
              and SWITCH.exists() and u.read(SWITCH)=="0"
              and not u.ARM.exists() and u.read(u.DRM)=="Off" and u.locked()
              and u.read(u.MIF)=="421000" and u.read("/sys/module/gs_decon/parameters/screen_off")=="1",
              "requires idle test kernel #11 or #8 trial with default policy and a locked phone")
    subprocess.run(["komodo-bootctl","check","/dev/disk/by-partlabel/devinfo","b"],check=True,timeout=4)
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],(fcntl.LOCK_SH if moving else fcntl.LOCK_EX)|fcntl.LOCK_NB)
    u.alarm_free()
    if a.PARAM.exists():
        u.require(a.read(a.LEASE)=="0" and a.read(a.PARAM/"errors")=="0", "MIF busy")
    u.reports.check_wifi()
    u.battery()
    u.cameras_idle()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    s=u.stats()
    owner=dict(initial="Off",inputs=u.mark(),level=u.read(u.LIGHT),miss=s["flip_timeouts"],late=s["flips_late"],
               unit=os.environ["INVOCATION_ID"],scanout_trial=True)
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    with u.ARM.open("x") as f: json.dump(owner,f)
    u.emit(level=owner["level"],miss=owner["miss"],late=owner["late"])
    if moving:
        u.require(a.PARAM.exists(),"requires adaptive MIF")
        return motion(owner,False,"--pulse" in sys.argv[1:])
    u.require(sys.argv[1:] in ([],["--reverse"]),"invalid test order")
    reverse=sys.argv[1:]==["--reverse"]
    for idle in (reverse,not reverse,not reverse,reverse):
        check(owner)
        u.require(u.locked() and u.read(u.DRM)=="Off","need blank locked display")
        change(idle)
        u.dpms("enable")
        time.sleep(1)
        wait(owner,2,True)
        u.require(u.read(u.MIF)=="2028000","unexpected MIF")
        u.rate(546000)
        wait(owner,1,True)
        s=check(owner)
        q=u.qread()
        t=time.monotonic()
        wait(owner,15,True)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        e=check(owner)
        hz=(e["frame_done"]-s["frame_done"])/dt
        u.emit(idle=idle,ticks=ticks,seconds=round(dt,4),mA=round(ticks*9000/65536/dt,2),transfers=round(hz,2),
               flips=e["flips"]-s["flips"],masked=e["trigger_masked"])
        u.require(ticks>0 and u.read(u.MIF)=="546000" and (hz<30 if idle else 58<hz<62),
                  "no effective pause or unstable reference")
        u.rate(u.STOCK)
        ensure_awake(owner)
        check(owner)
        u.dpms("disable")
        time.sleep(.65)
        wait(owner,.4,False)
        u.require(u.read(u.MIF)=="421000" and check(owner)["trigger_masked"],"bad blanking")
    u.emit(complete=True)

def restore():
    if not u.ARM.is_file(): return
    owner=json.loads(u.ARM.read_text())
    if not owner.get("scanout_trial") or owner["unit"]!=os.getenv("INVOCATION_ID"): return
    try:
        change(False)
        u.emit(idle_scanout=u.read(SWITCH))
    finally: u.restore()

if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally: restore()
