"""Utilization hint for the Komodo AoC non-wakeup sensor consumer only."""
from pathlib import Path
import os
import json
import subprocess
import sys

NAME="com.google.usf.non_wake_up"
POLICY=Path("/sys/devices/system/cpu/cpufreq/policy7/stats")
DEFAULT=1024
ECO=128

def entries(path):
    return {k.strip():v.strip() for k,_,v in
            (row.partition(":") for row in path.read_text().splitlines() if ":" in row)}

def identify(proc):
    if (proc/"comm").read_text().strip()!=NAME: raise RuntimeError("wrong consumer")
    status=entries(proc/"status")
    stat=(proc/"stat").read_text().rsplit(")",1)[1].split()
    if (status["Kthread"],status["PPid"],stat[37],stat[38])!=("1","2","1","1"):
        raise RuntimeError("unexpected thread or realtime priority")
    return [int(proc.name),int(stat[19])]

def find():
    matches=[]
    for file in Path("/proc").glob("[0-9]*/comm"):
        try:
            if file.read_text().strip()==NAME: matches.append(identify(file.parent))
        except (FileNotFoundError,ProcessLookupError):
            continue
    if len(matches)!=1: raise RuntimeError("need one USF non-wakeup kthread")
    return matches[0]

def current(identity):
    proc=Path("/proc")/str(identity[0])
    if identify(proc)!=identity: raise RuntimeError("sensor restarted")
    info=entries(proc/"sched")
    if any(int(info[k])!=DEFAULT for k in ("uclamp.max","effective uclamp.max")):
        raise RuntimeError("unexpected sensor maximum")
    minimum=int(info["uclamp.min"])
    if int(info["effective uclamp.min"])!=minimum: raise RuntimeError("overridden minimum")
    return minimum,int(info["nr_voluntary_switches"])

def change(identity,want):
    before,_=current(identity)
    if before==want: return
    if {want,before}!={DEFAULT,ECO}: raise RuntimeError("foreign utilization policy")
    if Path("/proc/sys/kernel/sched_util_clamp_min_rt_default").read_text().strip()!="1024":
        raise RuntimeError("RT defaults changed")
    subprocess.run(["/usr/bin/uclampset","-m",str(-1 if want==DEFAULT else want),
                    "-p",str(identity[0])],check=True,timeout=3,stdout=subprocess.DEVNULL)
    if current(identity)[0]!=want: raise RuntimeError("sensor utilization readback")

def snapshot(identity):
    minimum,switches=current(identity)
    freq={int(k):int(v) for k,v in (row.split() for row in (POLICY/"time_in_state").read_text().splitlines())}
    return minimum,switches,int((POLICY/"total_trans").read_text()),freq[2687000],sum(freq.values())

def delta(first,last):
    if first[0]!=last[0] or first[1]>=last[1] or last[4]<=first[4]:
        raise RuntimeError("sensor or CPU counters stalled")
    return dict(sensor_min=last[0],sensor_wakes=last[1]-first[1],trans7=last[2]-first[2],
                max7_pct=round(100*(last[3]-first[3])/(last[4]-first[4]),2))

def oneshot(action):
    state=Path("/run/komodo-sensor-power/owner")
    if not os.getenv("INVOCATION_ID") or not state.parent.is_dir():
        raise RuntimeError("run from komodo-sensor-power.service")
    if action=="restore":
        if not state.exists(): return
        identity=json.loads(state.read_text())
        try:
            if current(identity)[0]==ECO:
                change(identity,DEFAULT)
                print("Restored system default for USF non-wakeup")
        except (FileNotFoundError,ProcessLookupError):
            print("Original worker gone")
        state.unlink()
        return
    if action!="apply": raise RuntimeError("unknown operation")
    if (os.uname().release!="7.3.0-rc6-omamobile-komodo+" or
        not os.uname().version.startswith(("#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026","#13 SMP PREEMPT Thu Dec 17 01:20:36 UTC 2026")) or
        Path("/sys/firmware/devicetree/base/model").read_bytes().rstrip(b"\0")!=b"Google Pixel 9 Pro XL"):
        print("Skipping untested device or kernel")
        return
    if Path("/run/komodo-usage-state/owner.json").exists():
        raise RuntimeError("usage test owns sensor policy")
    identity=find()
    if current(identity)[0]!=DEFAULT: raise RuntimeError("non-default minimum, skipping")
    with state.open("x") as out: json.dump(identity,out)
    change(identity,ECO)
    print("USF non-wakeup uclamp.min",current(identity)[0],"max",DEFAULT)

if __name__=="__main__":
    oneshot(*sys.argv[1:])
