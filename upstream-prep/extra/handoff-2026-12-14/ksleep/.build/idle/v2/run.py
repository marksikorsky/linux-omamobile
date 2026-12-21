#!/usr/bin/python3
"""Supervised on-battery test for Komodo #8. Never unlock the screen."""
from pathlib import Path
import argparse
import fcntl
import json
import os
import pwd
import select
import signal
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import sensor
import reports
import c2
import adaptive
import usb_idle
sys.path.insert(0, str(BASE.parent))
from cp2_core import BATTERY, DECON, KEY, cameras_idle, read, require, write
from cp2_rtc import GAUGE, qread

MIF = "/sys/module/clk_acpm/parameters/mif_khz"
TOUCH = "/sys/kernel/irq/60/"
STOCK = 2028000
LOW = 421000
TEST = (STOCK, 1352000, 1014000, 845000, 676000, 546000, LOW)
RUN = Path("/run/komodo-usage-state")
ARM = RUN / "owner.json"
DRM = next(Path("/sys/class/drm").glob("card*-*/dpms"))
LIGHT = next(Path("/sys/class/backlight").glob("*/actual_brightness"))
account = pwd.getpwnam("phoneuser")
env = dict(HOME=account.pw_dir, PATH="/usr/bin:/bin", USER=account.pw_name,
           LOGNAME=account.pw_name, LANG="C.UTF-8", XDG_RUNTIME_DIR="/run/user/1000",
           WAYLAND_DISPLAY="wayland-1", OMARCHY_PATH="/usr/share/omarchy",
           DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus", QT_QPA_PLATFORM="wayland")
as_user = dict(user=account.pw_uid, group=account.pw_gid, env=env,
               extra_groups=os.getgrouplist(account.pw_name, account.pw_gid))
stopped = False

def stop(*unused):
    global stopped
    stopped = True

def mark():
    return [read(TOUCH+"per_cpu_count"), read(KEY+"_active_count")]

def stats():
    return {k:int(v,0) for k,v in (s.split() for s in read(DECON).splitlines())}

def dpms(action):
    subprocess.run(["hyprctl", "-i", "0", "dispatch", f'hl.dsp.dpms({{ action = "{action}" }})'],
                   timeout=5, check=True, stdout=subprocess.DEVNULL, **as_user)

def locked():
    user = as_user.copy()
    result = subprocess.check_output(["systemctl","--user","show-environment"], text=True,
                                     timeout=3, **user)
    instance, = [s.split("=",1)[1] for s in result.splitlines()
                 if s.startswith("HYPRLAND_INSTANCE_SIGNATURE=")]
    user["env"] = dict(env, HYPRLAND_INSTANCE_SIGNATURE=instance)
    status = subprocess.check_output(["omarchy-shell","lock","isLocked"], text=True,
                                     timeout=3, **user).strip()
    require(status in ("true","false"), "unknown lock state")
    return status == "true"

def emit(**fields):
    print(json.dumps(fields,separators=(",",":")),flush=True)

def battery():
    require(read(BATTERY+"status")=="Discharging" and int(read(BATTERY+"capacity"))>25
            and int(read(BATTERY+"temp"))<405, "battery or charging")

def alarm_free():
    require(not read("/sys/class/rtc/rtc0/wakealarm") and
            not Path("/sys/module/zuma_sleep").exists(), "sleep test in progress")

def guards(owner, lit=True):
    battery()
    require(not stopped and mark()==owner["inputs"], "interrupted or physical input")
    require(read("/sys/devices/platform/cpif/modem_state")=="ONLINE", "radio changed")
    if not lit: return
    values=stats()
    require(read(DRM)=="On" and read(LIGHT)==owner["level"] and
            values["refresh_hz"]==60 and values["trigger_masked"]==0 and
            values["flip_timeouts"]==owner["miss"], "display changed")
    cameras_idle()

def rate(khz):
    require(khz in TEST or khz==LOW, "unsupported clock")
    if int(read(MIF))!=khz:
        write(MIF,str(khz))
        time.sleep(.035)
    require(int(read(MIF))==khz,"firmware rate mismatch")

def restore():
    if not ARM.is_file(): return
    owner=json.loads(ARM.read_text())
    if owner["unit"] != os.getenv("INVOCATION_ID"): return
    try:
        if owner.get("usb"):
            usb_idle.restore()
            emit(usb_restored=True)
        if owner.get("adaptive"):
            adaptive.unload()
            emit(mif_unloaded=True)
        if owner.get("c2"):
            c2.close()
            c2.check()
            emit(c2_restored=True)
        if "sensor" in owner:
            sensor.change(owner["sensor"],sensor.DEFAULT)
            emit(sensor_restored=sensor.current(owner["sensor"])[0])
    finally:
        try:
            restore_display(owner)
        finally:
            if owner.get("meters"):
                from loads import release
                release()
                emit(meter_released=True)
            if owner.get("reports"): reports.restore()
            if owner.get("wireless"): wireless("on")
    ARM.unlink()

def restore_display(owner):
    rate(STOCK if read(DRM)=="On" else LOW)
    if (owner["initial"]=="Off" and read(DRM)=="On" and mark()==owner["inputs"]
            and read("/sys/devices/platform/cpif/modem_state")=="ONLINE"):
        try:
            subprocess.run(["./phone_idle.py"],cwd=BASE.parent,check=True,
                           stdout=subprocess.DEVNULL,timeout=4)
        except (OSError,subprocess.SubprocessError):
            pass
        else:
            if mark()==owner["inputs"]:
                dpms("disable")
                for _ in range(30):
                    if read(DRM)=="Off" or mark()!=owner["inputs"]: break
                    time.sleep(.05)
    time.sleep(.25)
    rate(STOCK if read(DRM)=="On" else LOW)
    emit(restored=read(DRM),mif=int(read(MIF)),timeouts=stats()["flip_timeouts"])

def reply(app,owner,timeout,policy=None):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if select.select([app.stdout],[],[],.75)[0]:
            line=app.stdout.readline(2048)
            require(line,"renderer stopped")
            return json.loads(line)
        guards(owner)
        if policy is not None:
            policy.step(stats())
    raise RuntimeError("renderer timeout")

def wireless(target=None):
    cmd=["iw","dev","wlp1s0"]
    if target is not None:
        require(target in ("on","off"),"invalid power_save")
        subprocess.run(cmd+["set","power_save",target],check=True,timeout=3)
    result=subprocess.check_output(cmd+["get","power_save"],timeout=3,text=True).strip()
    require(result in ("Power save: on","Power save: off"),"no Wi-Fi status")
    value=result.split()[-1]
    require(target is None or value==target,"Wi-Fi setting not applied")
    return value

def activity():
    with open("/proc/stat") as f:
        cpu = list(map(int, f.readline().split()[1:9]))
    with open("/sys/kernel/debug/wakeup_sources") as f:
        header=f.readline().split()
        modem=next((int(row[header.index("total_time")]) for line in f
                    if (row:=line.split()) and row[0]=="s5100_wake_lock"),None)
    return (sum(cpu),cpu[3]+cpu[4],
            int(read("/sys/class/devfreq/1f000000.gpu/device/power/runtime_active_time")),modem)

def run_phase(app,owner,phase,duration,khz,cycle,policy=None):
    guards(owner)
    if owner.get("c2"):
        mask=owner["cores"] if owner["c2"][cycle]=="B" else ""
        c2.check(mask)
        c0=c2.counts()
    permitted={khz,546000} if policy else {khz}
    first=int(read(MIF))
    require(first in permitted,"memory rate changed")
    if owner.get("usb"):
        usb_idle.check(owner["usb"][cycle]=="B")
    start=stats()
    v0=int(read(BATTERY+"voltage_now"))
    a0,b0,g0,m0=activity()
    s0=sensor.snapshot(owner["sensor"]) if "sensor" in owner else None
    if owner.get("reports"):
        reports.check_wifi()
        r0,n0=reports.status()
        require(r0 is (owner["reports"][cycle]=="A"),"unexpected modem state")
    if owner.get("meters"):
        from loads import READOUT
        READOUT.read_text()
    q0=qread()
    t0=time.monotonic()
    if owner.get("pulse") and phase=="scroll":
        (adaptive.PARAM/"pulse").write_text("1\n")
    command_ms=(time.monotonic()-t0)*1000
    app.stdin.write(f"{phase} {duration}\n".encode())
    app.stdin.flush()
    result=reply(app,owner,duration+3,policy)
    q1=qread()
    dt=time.monotonic()-t0
    if owner.get("meters"):
        raw=READOUT.read_text().splitlines()
        require(len(raw)==2,"invalid meter sample")
    v1=int(read(BATTERY+"voltage_now"))
    a1,b1,g1,m1=activity()
    modem=None if m0 is None or m1 is None else m1-m0
    extra=sensor.delta(s0,sensor.snapshot(owner["sensor"])) if s0 else {}
    if owner.get("usb"):
        usb_idle.check(owner["usb"][cycle]=="B")
        extra.update(usb=usb_idle.read(usb_idle.STATUS))
    if owner.get("adaptive"):
        last=int(read(MIF))
        counts=adaptive.counters()
        require(not counts["errors"] and (phase=="read" or last==STOCK),"memory boost failed")
        extra.update(adaptive="dynamic" if policy else "stock",start_khz=first,end_khz=last,**counts)
        if owner.get("pulse"):
            extra.update(pulse=phase=="scroll",command_ms=round(command_ms,3))
    if owner.get("meters"):
        extra.update(raw=raw,meters=owner["meters"])
    if owner.get("c2"):
        c2.check(mask)
        counts=c2.delta(c0,c2.counts(),mask)
        require(not mask or sum(counts["usage"])>0, "no C2 entries")
        extra.update(c2=mask or "off",entries=counts["usage"],idle_us=counts["time"],rejected=counts["rejected"])
    if owner.get("reports"):
        reports.check_wifi()
        r1,n1=reports.status()
        require(r0 is r1 and n1>=n0,"reports changed")
        extra.update(reports="standard" if r0 else "quiet",signals=n1-n0)
    if owner.get("wireless"):
        reports.check_wifi()
        state=wireless()
        require(state==("off" if owner["wireless"][cycle]=="A" else "on"),"power save changed")
        extra.update(wifi=state)
    end=stats()
    guards(owner)
    require(int(read(MIF)) in permitted and result["phase"]==phase and
            duration-.05<=dt<duration+.45,"phase changed")
    ticks=((q0-q1+2**31)%2**32)-2**31
    ma=ticks*2.5*3600/65536/dt
    fps=(end["frame_done"]-start["frame_done"])/dt
    require(ticks>0 and 58<=fps<=62,"invalid charge delta or scanout")
    emit(**result,cycle=cycle,mif=khz,seconds=round(dt,5),ticks=ticks,mA=round(ma,2),
         watts=round(ma*(v0+v1)/2e9,3),scan=round(fps,2),flips=end["flips"]-start["flips"],
         late_flips=end["flips_late"]-start["flips_late"],temp=int(read(BATTERY+"temp")),
         cpu_pct=round(100*(1-(b1-b0)/(a1-a0)),2),gpu_ms=g1-g0,cp_lock_ms=modem,**extra)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("rates",nargs="+",type=int,choices=TEST)
    parser.add_argument("--window",action="store_true")
    parser.add_argument("--sensor",help="one A (default) or B (sensor min 128) per cycle")
    parser.add_argument("--reports",help="A standard or B reduced optional reports, one per cycle")
    parser.add_argument("--wireless",help="A Wi-Fi power save off, B on, one per cycle")
    parser.add_argument("--c2",help="A WFI, B per-core C2 on 1..7")
    parser.add_argument("--cores",choices=["4567","456",c2.DEFAULT],default=c2.DEFAULT)
    parser.add_argument("--meters",choices=["awake","external"])
    parser.add_argument("--usb",help="A active, B unplugged DWC3 runtime suspend")
    parser.add_argument("--adaptive",help="A stock MIF, B idle reduction until GPU resume")
    parser.add_argument("--pulse",action="store_true",help="notify the clock policy at scroll start")
    test=parser.add_mutually_exclusive_group()
    test.add_argument("--reading",action="store_true")
    test.add_argument("--onset",action="store_true",help="repeat first-frame latency tests")
    test.add_argument("--motion",action="store_true",help="repeat heavy transitions only")
    test.add_argument("--scrolling",action="store_true",help="measure sustained scrolling at 60 Hz")
    parser.add_argument("--seconds",type=int,choices=range(8,29),default=12)
    args=parser.parse_args()
    if args.usb is not None:
        require(args.meters=="external" and args.reading and args.seconds<=19 and
                set(args.usb)<=set("AB") and len(args.usb)==len(args.rates) and
                not any([args.adaptive,args.sensor,args.wireless,args.reports,args.window]) and
                locked(),"unexpected USB plan")
        reports.check_wifi()
        usb_idle.preflight()
    if args.pulse: require(args.adaptive and not args.reading,"pulse needs a motion test")
    if args.onset:
        require(args.adaptive and not args.meters,"onset is for the GPU resume test")
    if args.adaptive is not None:
        require(set(args.rates)=={STOCK} and not any((args.sensor,args.reports,args.wireless,
                args.c2,args.window)) and set(args.adaptive)<=set("AB") and
                len(args.adaptive)==len(args.rates) and locked(),"invalid MIF plan")
        reports.check_wifi()
    if min(args.rates)<845000:
        require(args.reading and not args.window and locked(),"only static at low MIF")
    if min(args.rates)==LOW:
        require(args.meters and args.c2 and args.cores=="4567" and
                args.seconds<=23,"421 MHz static trial only")
    if args.meters:
        import hashlib
        from loads import METER, MINE, HASH, READOUT
        require(not args.window and not args.wireless and not args.sensor and not MINE.exists()
                and not READOUT.exists() and hashlib.sha256(METER.read_bytes()).hexdigest()==HASH
                and locked(),"meter preflight")
    if args.c2 is not None:
        require(not args.sensor and not args.reports and not args.wireless and not args.window
                and len(args.c2)==len(args.rates) and set(args.c2)<=set("AB"),"C2 series")
        c2.verify()
        c2.check()
        reports.check_wifi()
    if args.wireless is not None:
        require(not args.sensor and not args.reports and not args.window and set(args.rates)=={STOCK}
                and len(args.wireless)==len(args.rates) and set(args.wireless)<=set("AB")
                and wireless()=="on","unexpected wireless plan")
        reports.check_wifi()
    if args.reports is not None:
        steady=(args.reading and args.meters=="external" and set(args.rates)=={546000})
        require(not args.sensor and not args.window and (set(args.rates)=={STOCK} or steady) and
                len(args.reports)==len(args.rates) and set(args.reports)<=set("AB"),"invalid reports test")
        reports.check_wifi()
    if args.sensor is not None:
        require(len(args.sensor)==len(args.rates) and set(args.sensor)<=set("AB")
                and set(args.rates)=={STOCK},"sensor trial requires stock MIF")
    require(len(args.rates)<=4 and account.pw_uid==1000 and
            os.uname().version.startswith("#8 ") and os.getenv("INVOCATION_ID"),"supervised Komodo #8 only")
    os.chdir(BASE.parent)
    RUN.mkdir(mode=0o700,exist_ok=True)
    require(not ARM.exists(),"pending restore")
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    alarm_free()
    battery()
    cameras_idle()
    require(read(TOUCH+"actions")=="spi0.0" and read(GAUGE+"name")=="max77779-fg" and
            Path(GAUGE+"of_node/shunt-resistor-micro-ohms").read_bytes()==(2000).to_bytes(4,"big"),"wrong hardware")
    require(not args.window or not locked(),"locked, use buffer mode")
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    qread()
    initial=read(DRM)
    require(initial in ("On","Off") and int(read(MIF))==(STOCK if initial=="On" else LOW),
            "unexpected initial display or MIF state")
    owner=dict(initial=initial,inputs=mark(),level=read(LIGHT),miss=stats()["flip_timeouts"])
    if args.usb:
        require(initial=="Off","USB needs idle display")
        owner["usb"]=args.usb
    if args.adaptive:
        require(initial=="Off","adaptive needs idle screen")
        owner["adaptive"]=args.adaptive
        owner["pulse"]=args.pulse
    if args.meters: owner["meters"]=args.meters
    if args.c2:
        require(initial=="Off" and locked(),"C2 test needs idle screen")
        owner["c2"]=args.c2
        owner["cores"]=args.cores
    if args.wireless: owner["wireless"]=args.wireless
    if args.reports:
        require(initial=="Off" and locked(),"need idle lock screen")
        owner["reports"]=args.reports
    if args.sensor:
        owner["sensor"]=sensor.find()
        require(sensor.current(owner["sensor"])[0]==sensor.DEFAULT,"sensor policy already applied")
    emit(**{k:owner[k] for k in ("initial","level","miss")},locked=locked(),rates=args.rates)
    guards(owner,False)
    owner["unit"]=os.environ["INVOCATION_ID"]
    with ARM.open("x") as f: json.dump(owner,f)
    if args.adaptive: adaptive.load()
    if args.meters:
        with MINE.open("x") as f: f.write(os.environ["INVOCATION_ID"])
        subprocess.run(["insmod",str(METER),args.meters+"=1"],check=True,timeout=5)
    if initial=="Off": dpms("enable")
    time.sleep(1.4)
    guards(owner)
    rate(STOCK)
    app=subprocess.Popen([str(BASE/"feed"),"--window" if args.window else "--buffer"],
                         cwd=BASE,stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0,**as_user)
    try:
        emit(**reply(app,owner,6))
        for phase in ("scroll","open","read"):
            app.stdin.write(f"{phase} 1\n".encode())
            app.stdin.flush()
            require(reply(app,owner,4)["phase"]==phase,"warmup")
        phases=[("read",8),("scroll",8),("open",6)]
        if args.reading: phases=[("read",args.seconds)]
        if args.onset: phases=[("read",4),("scroll",2)]*4
        if args.motion: phases=[("open",args.seconds)]
        if args.scrolling: phases=[("scroll",args.seconds)]
        for i,khz in enumerate(args.rates):
            guards(owner)
            policy=None
            if args.usb:
                reports.check_wifi()
                usb_idle.switch(args.usb[i]=="B")
                time.sleep(.75)
                guards(owner)
            if args.adaptive:
                adaptive.cancel()
                reports.check_wifi()
                if args.adaptive[i]=="B": policy=adaptive.Still()
            if args.c2:
                c2.close()
                reports.check_wifi()
                if args.c2[i]=="B": c2.arm(args.cores,sum(s for _,s in phases)+6)
            rate(khz)
            if args.sensor:
                sensor.change(owner["sensor"],sensor.DEFAULT if args.sensor[i]=="A" else sensor.ECO)
            if args.wireless:
                reports.check_wifi()
                desired="off" if args.wireless[i]=="A" else "on"
                if wireless()!=desired: wireless(desired)
                time.sleep(1)
            if args.reports:
                reports.check_wifi()
                subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
                reports.hint(args.reports[i]=="A",sum(s for _,s in phases)+4)
                time.sleep(1)
            time.sleep(.45)
            for phase,seconds in phases: run_phase(app,owner,phase,seconds,khz,i,policy)
        app.stdin.close()
        require(app.wait(timeout=4)==0,"app error")
        emit(completed=len(args.rates))
    finally:
        if app.poll() is None:
            app.terminate()
            try: app.wait(timeout=2)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait()

if __name__=="__main__":
    locks=[]
    if sys.argv[1:]==["--restore"]:
        restore()
    else:
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,stop)
        try: main()
        finally:
            if locks and len(locks)==2 and ARM.exists(): restore()
