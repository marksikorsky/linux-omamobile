"""Compare OLED loads on the lock screen, restoring the exact initial level."""
import fcntl, hashlib, json, os, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import run as u
import loads as m
import adaptive as a

SET=u.LIGHT.with_name("brightness")
NORMAL="1341"
LOW="720"
locks=[]

def settle(owner,sec):
    until=time.monotonic()+sec
    while True:
        u.guards(owner)
        left=until-time.monotonic()
        if left<=0: return
        time.sleep(min(left,.75))

def lux():
    from gi.repository import Gio,GLib
    b=Gio.bus_get_sync(Gio.BusType.SYSTEM,None)
    dest="net.hadess.SensorProxy"
    def call(name,interface=dest,args=None):
        return b.call_sync(dest,"/net/hadess/SensorProxy",interface,name,args,None,Gio.DBusCallFlags.NONE,2000,None)
    call("ClaimLight")
    try:
        for i in range(5):
            time.sleep(1)
            u.emit(lux=call("Get","org.freedesktop.DBus.Properties",GLib.Variant("(ss)",(dest,"LightLevel"))).unpack()[0])
    finally:
        call("ReleaseLight")

def main():
    os.chdir(u.BASE.parent)
    u.require(sys.argv[1:] in ([],["--panel"]),"unexpected args")
    panel=sys.argv[1:]==["--panel"]
    if panel:
        u.require(u.read(u.PANEL)=="0" and u.PANEL.with_name("driver").resolve().name=="gs-decon-lab"
                  and u.read("/sys/module/komodo_scan/parameters/screen_off")=="1","panel preflight")
    u.require(os.getenv("INVOCATION_ID") and not u.ARM.exists() and u.read(u.DRM)=="Off"
              and u.locked() and u.read(u.MIF)=="421000" and u.read(SET)==u.read(u.LIGHT)==NORMAL
              and u.read(SET.with_name("max_brightness"))=="3271" and a.PARAM.exists()
              and os.uname().version.startswith("#11 ") and not m.MINE.exists() and not m.READOUT.exists()
              and hashlib.sha256(m.METER.read_bytes()).hexdigest()==m.HASH,"level preflight")
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_SH|fcntl.LOCK_NB)
    u.alarm_free()
    u.reports.check_wifi()
    u.cameras_idle()
    u.battery()
    subprocess.run(["./phone_idle.py"],check=True,timeout=4,stdout=subprocess.DEVNULL)
    owner=dict(initial="Off",inputs=u.mark(),level=NORMAL,miss=u.stats()["flip_timeouts"],
               unit=os.environ["INVOCATION_ID"],meters="external",level_trial=True,panel=panel)
    u.RUN.mkdir(mode=0o700,exist_ok=True)
    with u.ARM.open("x") as f: json.dump(owner,f)
    if panel: u.write(u.PANEL,"1")
    u.dpms("enable")
    time.sleep(1.4)
    u.guards(owner)
    if not panel: lux()
    with m.MINE.open("x") as f: f.write(owner["unit"])
    subprocess.run(["insmod",str(m.METER),"external=1"],check=True,timeout=5)
    for level in [NORMAL,LOW,LOW,NORMAL]:
        u.guards(owner)
        if level!=owner["level"]:
            u.write(SET,level)
            owner["level"]=level
            time.sleep(.25)
        settle(owner,3)
        m.READOUT.read_text()
        start=u.stats()
        khz=u.read(u.MIF)
        q=u.qread()
        t=time.monotonic()
        settle(owner,16)
        ticks=((q-u.qread()+2**31)%2**32)-2**31
        dt=time.monotonic()-t
        raw=m.READOUT.read_text().splitlines()
        end=u.stats()
        fps=(end["frame_done"]-start["frame_done"])/dt
        u.require(ticks>0 and (0<=fps<10 if panel else 58<fps<62) and len(raw)==2
                  and not a.counters()["errors"] and not end["panel_asleep"],"bad level trial")
        u.emit(level=level,start=khz,end=u.read(u.MIF),ticks=ticks,sec=round(dt,4),panel=panel,
               mA=round(ticks*9000/65536/dt,2),fps=round(fps,2),flips=end["flips"]-start["flips"],raw=raw)
    u.emit(complete=True)

def restore():
    if not u.ARM.is_file(): return
    owner=json.loads(u.ARM.read_text())
    if not owner.get("level_trial") or owner["unit"]!=os.getenv("INVOCATION_ID"): return
    try:
        if u.read(SET)==LOW: u.write(SET,NORMAL)
        u.emit(final_level=u.read(SET))
    finally:
        u.restore()

if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,u.stop)
    try:
        if sys.argv[1:]!=["--restore"]: main()
    finally:
        restore()
