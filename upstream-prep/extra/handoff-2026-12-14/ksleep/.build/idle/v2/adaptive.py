"""Boot-local screen-on MIF policy. Only the kernel may extend or end a lease."""
from pathlib import Path
import errno, hashlib, os, subprocess, time

MODULE=Path("/run/komodo_mif.ko")
SHA="5438d627d9679b86e0472727415364c9cc9bfae20e38872c163344bb44ecdad8"
PARAM=Path("/sys/module/komodo_mif/parameters")
LEASE=PARAM/"lease"
GPU=Path("/sys/class/devfreq/1f000000.gpu/device/power/runtime_status")
ARM=Path("/run/komodo-usage-state/mif.owner")
DRM=Path("/sys/class/drm/card0-DSI-1/dpms")
MIF=Path("/sys/module/clk_acpm/parameters/mif_khz")
TOUCH=Path("/sys/kernel/irq/60/per_cpu_count")
CAM=[Path("/sys/bus/i2c/devices")/dev/"power/runtime_status" for dev in ("0-001a","3-003d")]

def read(p): return p.read_text().strip()
def need(ok,why):
    if not ok: raise RuntimeError(why)

def load():
    need(not PARAM.exists() and not ARM.exists() and os.environ.get("INVOCATION_ID") and
         os.uname().version.startswith("#8 ") and hashlib.sha256(MODULE.read_bytes()).hexdigest()==SHA,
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
    return {k:int(read(PARAM/k)) for k in ("enters","resumes","last_us","max_us","errors","low_us","lease")}

def cancel(): LEASE.write_text("0\n")

class Still:
    def __init__(self):
        self.mark=None
        self.since=None
    def step(self,stat):
        now=time.monotonic()
        mark=(stat["flips"],read(TOUCH))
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
