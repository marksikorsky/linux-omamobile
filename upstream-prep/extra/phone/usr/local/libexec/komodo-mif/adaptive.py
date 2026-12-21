"""Boot-local screen-on MIF policy. Only the kernel may extend or end a lease."""
from pathlib import Path
import errno, hashlib, os, subprocess, time

MODULE=Path("/run/komodo_mif.ko")
SHA="c0651a4ef38b2334fce655493df74fdaa520285195ae06a6f64ad665f70bc7bc"
PARAM=Path("/sys/module/komodo_mif/parameters")
LEASE=PARAM/"lease"
GPU=Path("/sys/class/devfreq/1f000000.gpu/device/power/runtime_status")
FREQ=Path("/sys/class/devfreq/1f000000.gpu/cur_freq")
ARM=Path("/run/komodo-usage-state/mif.owner")
DRM=Path("/sys/class/drm/card0-DSI-1/dpms")
MIF=Path("/sys/module/clk_acpm/parameters/mif_khz")
TOUCH=None
IRQ_ROOT=Path("/sys/kernel/irq")
INPUT_ROOT=Path("/sys/bus/spi/drivers/synaptics-tcm/spi0.0/input")
CAM=[Path("/sys/bus/i2c/devices")/dev/"power/runtime_status" for dev in ("0-001a","3-003d")]

def read(p): return p.read_text().strip()
def need(ok,why):
    if not ok: raise RuntimeError(why)

def discover_touch():
    names=list(INPUT_ROOT.glob("input[0-9]*/name"))
    if not names: return None
    need(len(names)==1 and read(names[0])=="Synaptics TouchComm Touchscreen",
         "unexpected touchscreen")
    matches=[]
    for path in IRQ_ROOT.glob("[0-9]*/actions"):
        try:
            actions=[s.strip() for s in read(path).split(",")]
        except FileNotFoundError:
            continue
        if "spi0.0" in actions:
            need(len(actions)==1,"shared touchscreen IRQ")
            matches.append(path.with_name("per_cpu_count"))
    need(len(matches)<=1,"ambiguous touchscreen IRQ")
    return matches[0] if matches and matches[0].is_file() else None

def load():
    global TOUCH
    TOUCH=discover_touch()
    need(TOUCH is not None,"missing touchscreen IRQ")
    need(not PARAM.exists() and not ARM.exists() and os.environ.get("INVOCATION_ID") and
         os.uname().version.startswith(("#11 ","#13 ")) and hashlib.sha256(MODULE.read_bytes()).hexdigest()==SHA,
         "MIF test module unavailable, already owned or mismatched")
    with ARM.open("x") as f: f.write(os.environ["INVOCATION_ID"])
    subprocess.run(["insmod",str(MODULE)],timeout=5,check=True)
    need(read(LEASE)=="0" and read(PARAM/"errors")=="0" and read(PARAM/"listening")=="Y",
         "bad MIF governor state")

def unload():
    if not ARM.is_file() or read(ARM)!=os.getenv("INVOCATION_ID"): return
    if PARAM.exists(): subprocess.run(["rmmod","komodo_mif"],timeout=5,check=True)
    ARM.unlink()

def counters():
    return {k:int(read(PARAM/k)) for k in ("enters","resumes","last_us","max_us","errors","low_us",
                                           "light_us","light_enters","lease","bursts")}

def cancel(): LEASE.write_text("0\n")

class Still:
    def __init__(self):
        self.touch=TOUCH or discover_touch()
        need(self.touch is not None,"missing touchscreen IRQ")
        self.mark=None
        self.since=None
    def step(self,stat):
        now=time.monotonic()
        mark=(stat["flips"],read(self.touch))
        available=(read(DRM)=="On" and stat["refresh_hz"]==60 and not stat["trigger_masked"]
                   and not stat["panel_asleep"] and read(GPU)=="suspended"
                   and all(read(p)=="suspended" for p in CAM))
        if not available or mark!=self.mark:
            self.since=now if available else None
            self.mark=mark
            if read(LEASE)!="0": cancel()
            return
        if self.since is None: self.since=now
        if now-self.since<.65: return
        try:
            LEASE.write_text("3\n")
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN,errno.EBUSY): raise
            self.since=None
        need(read(PARAM/"errors")=="0","MIF firmware error")

class Adaptive:
    """Require a sustained, low-OPP GPU load before reducing moving-frame bandwidth."""
    def __init__(self):
        self.still=Still()
        self.previous=None
        self.light=False

    def step(self,stat):
        now=time.monotonic()
        candidate=(read(DRM)=="On" and stat["refresh_hz"]==60 and not stat["trigger_masked"]
                   and not stat["panel_asleep"] and read(GPU)=="active"
                   and all(read(p)=="suspended" for p in CAM) and read(FREQ)=="150000000")
        if not candidate:
            self.previous=None
            if self.light:
                cancel()
                self.light=False
            self.still.step(stat)
            return
        marker=read(GPU.with_name("runtime_suspended_time"))
        if self.previous is None or marker!=self.previous[1]:
            self.still=Still()
            if read(LEASE)!="0": cancel()
            self.previous=now,marker
            self.light=False
            return
        if now-self.previous[0]<.45: return
        if self.light and read(LEASE)=="0":
            # The kernel boosted in response to a new input burst or OPP.
            self.light=False
            self.previous=now,marker
            return
        try:
            (PARAM/"light").write_text("2\n")
            self.light=True
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN,errno.EBUSY): raise
            self.previous=None
        need(read(PARAM/"errors")=="0","MIF firmware error")
