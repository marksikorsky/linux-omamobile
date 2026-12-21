"""Local, boot-only CPU idle trial for Komodo #8, no system suspend."""
from pathlib import Path
import fcntl
import hashlib
import os
import subprocess
import sys
import struct
import time

CPU=Path("/sys/devices/system/cpu")
BUS=Path("/sys/bus/platform")
WINDOW=Path("/sys/module/komodo_c2/parameters/seconds")
MODULE=Path("/run/komodo_c2.ko")
SHA="86278d398d9837e98d3bb8b62a605c37faeeee1befadd9a9b88ef885cf3449d8"
CPUS=range(8)
DEFAULT="1234567"

def need(ok,msg):
    if not ok: raise RuntimeError(msg)

def get(p): return p.read_text().strip()

def put(p,n):
    with p.open("w") as f: f.write(str(n)+"\n")
    need(get(p)==str(n),f"readback {p}")

def state(i): return CPU/f"cpu{i}/cpuidle/state1"

def verify():
    need(get(CPU/"online")=="0-7" and get(CPU/"cpuidle/current_governor")=="menu" and
         get(CPU/"cpuidle/current_driver")=="psci_idle","cpuidle driver")
    for i in CPUS:
        p=state(i)
        model,latency,residency=("a520",230,2000) if i<=3 else (
            ("a720",340,2500) if i<=6 else ("x4",455,3500))
        need(get(p/"desc")=="C2" and get(p/"name")==f"cpu-{model}-sleep" and
             get(p/"latency")==str(latency) and get(p/"residency")==str(residency) and
             get(p.parent/"state0/name")=="WFI" and get(p.parent/"state0/disable")=="0" and
             not (p.parent/"state2").exists(),f"CPU{i} state")

def counts():
    return {k:[int(get(state(i)/k)) for i in CPUS] for k in ("usage","time","rejected")}

def qos():
    with open("/dev/cpu_dma_latency","rb",buffering=0) as f:
        return struct.unpack("i",f.read(4))[0]

def delta(a,b,cores):
    d={key:[y-x for x,y in zip(a[key],b[key])] for key in a}
    for i in CPUS:
        need(all(d[k][i]>=0 for k in d),f"CPU{i} counters reset")
        # An idle attempt can return without sleeping. Keep the count,
        # require actual residence and stop on repeated/large failures.
        need(d["rejected"][i]*9<=d["usage"][i],f"CPU{i} too many rejected entries {d}")
        if str(i) not in cores:
            need(all(d[k][i]==0 for k in d), f"unexpected CPU{i} C2")
    return d

def close():
    if not WINDOW.exists() or get(WINDOW)=="-1": return
    put(WINDOW,0)
    time.sleep(.03)
    for i in CPUS:
        d=state(i)/"disable"
        if d.exists() and get(d)!="1": put(d,1)
    time.sleep(.05)

def check(cores=""):
    need(int(get(WINDOW))>0 if cores else get(WINDOW)=="0", "C2 guard expired or unexpected")
    for i in CPUS:
        need(get(state(i)/"disable")==("0" if str(i) in cores else "1"), "unexpected idle mask")

def arm(cores,seconds):
    need(cores and set(cores)<=set(DEFAULT) and len(set(cores))==len(cores)
         and 1<=seconds<=135,"unsupported cores or duration")
    verify()
    check()
    for i in cores: put(state(int(i))/"disable",0)
    put(WINDOW,seconds)
    check(cores)

def register(u):
    need(not WINDOW.exists() and not (BUS/"devices/psci-cpuidle/driver").exists() and
         get(CPU/"cpuidle/current_driver")=="none" and
         not Path("/sys/firmware/devicetree/base/cpus/idle-states").exists() and
         get(CPU/"cpuidle/current_governor")=="menu" and get(CPU/"online")=="0-7","unexpected cpuidle")
    need(hashlib.sha256(MODULE.read_bytes()).hexdigest()==SHA,"module mismatch")
    subprocess.run(["insmod",str(MODULE)],check=True,timeout=8)
    need(get(WINDOW)=="0","expected guard")
    if not (BUS/"devices/psci-cpuidle/driver").exists():
        (BUS/"drivers/psci-cpuidle/bind").write_text("psci-cpuidle\n")
    close()
    verify()
    check()
    time.sleep(1)
    data=counts()
    u.emit(registered=True,**data)
    need(all(not any(v) for v in data.values()),"C2 entry during registration")

def main(u,action):
    need(os.getenv("INVOCATION_ID") and os.uname().version.startswith("#11 ") and
         os.uname().release=="7.3.0-rc6-omamobile-komodo+","supervised #8 only")
    files=[]
    for name in ("komodo-blank","zuma-test"):
        files.append(open("/run/"+name+".lock","a"))
        fcntl.flock(files[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    if action=="seal":
        close()
        if (BUS/"devices/psci-cpuidle/driver").exists(): check()
        put(WINDOW,-1)
        u.emit(sealed=True)
        return
    os.chdir(u.BASE.parent)
    need("slot b successful: yes" in subprocess.check_output(
         ["komodo-bootctl","check","/dev/disk/by-partlabel/devinfo","b"],text=True)
         and 'androidboot.slot_suffix = "_b"' in get(Path("/proc/bootconfig")),"slot")
    u.alarm_free()
    u.battery()
    u.cameras_idle()
    u.reports.check_wifi()
    subprocess.run(["./phone_idle.py"],check=True,timeout=5,stdout=subprocess.DEVNULL)
    need(u.read(u.DRM)=="Off" and u.locked() and not u.ARM.exists(),"not locked and idle")
    owner=dict(inputs=u.mark())
    def safe():
        u.guards(owner,False)
        need(u.read(u.DRM)=="Off" and u.read(u.MIF)==str(u.LOW),"display or MIF changed")
    time.sleep(1)
    safe()
    try:
        if action=="register":
            register(u)
            return
        # A lone CPU often hosts its own broadcast timer and must remain
        # in WFI. With two eligible CPUs, one can use the other's timer.
        if action=="probe": groups=["67","23","4567",DEFAULT]
        elif action=="measure": groups=["",DEFAULT,DEFAULT,""]
        else: raise ValueError(action)
        verify()
        check()
        for cores in groups:
            safe()
            n=8 if action=="probe" else 16
            if cores: arm(cores,n+3)
            time.sleep(.25)
            check(cores)
            a=counts()
            q=u.qread()
            t=time.monotonic()
            limits=[]
            for _ in range(2*n):
                time.sleep(.5)
                limits.append(qos())
                safe()
            ticks=((q-u.qread()+2**31)%2**32)-2**31
            duration=time.monotonic()-t
            b=counts()
            check(cores)
            close()
            d=delta(a,b,cores)
            u.emit(cores=cores,ticks=ticks,seconds=duration,blocked=limits.count(0),mA=round(ticks*9000/65536/duration,2),**d)
            need((not cores or sum(d["usage"])>0) and ticks>0,"no entries")
            time.sleep(.4)
            u.reports.check_wifi()
    finally:
        close()

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import run
    if sys.argv[1:]==["--restore"]: close()
    else: main(run,sys.argv[1])
