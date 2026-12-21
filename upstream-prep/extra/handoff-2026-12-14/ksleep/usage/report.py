#!/usr/bin/env python3
"""Summarize complete runs. Compare identical phase and duration mixes only."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import statistics
import sys

def rows(path):
    log = [json.loads(s) for s in Path(path).read_text().splitlines() if s.startswith("{")]
    if not log or "initial" not in log[0]:
        raise ValueError(f"{path}: incomplete or aborted")
    meta=log[0]
    if any(r.get("power_source") == "USB" for r in log):
        raise ValueError(f"{path}: USB rail trial has no battery measurement")
    end=log[-2] if len(log)>1 and log[-1].get("meter_released") is True else log[-1]
    if "restored" not in end or end["timeouts"]!=meta["miss"] or not any(r.get("completed")==len(meta["rates"]) for r in log):
        raise ValueError(f"{path}: display timeout or incomplete")
    if end["restored"] != meta["initial"]:
        print(f"{path}: check final DPMS separately",file=sys.stderr)
    for r in log:
        if "phase" not in r: continue
        if "gpu_floor" in r and not any(z.get("gpu_restored")=="150000000" for z in log):
            raise ValueError(f"{path}: GPU floor restore not logged")
        if "usb" in r and not any(z.get("usb_restored") is True for z in log):
            raise ValueError(f"{path}: USB restore not logged")
        if r.get("adaptive")=="installed":
            if not any(z.get("service_ok") is True for z in log):
                raise ValueError(f"{path}: installed service unverified")
            if r.get("scanout_test"):
                if r.get("observe_panel"):
                    if not any(z.get("panel_service_ok") is True for z in log):
                        raise ValueError(f"{path}: panel service unverified")
                elif not any(z.get("idle_scanout")=="0" for z in log):
                    raise ValueError(f"{path}: idle scanout restoration not logged")
                if (r["phase"]=="read" and not 0<=r["scan"]<30 or
                        r["phase"]!="read" and not 58<=r["scan"]<=62):
                    raise ValueError(f"{path}: unexpected transfers")
        elif "adaptive" in r and not any(z.get("mif_unloaded") is True for z in log):
            raise ValueError(f"{path}: MIF policy restoration not logged")
        if "meters" in r and not any(z.get("meter_released") is True for z in log):
            raise ValueError(f"{path}: meter restoration not logged")
        if "c2" in r and not any(z.get("c2_restored") is True for z in log):
            raise ValueError(f"{path}: C2 restoration not logged")
        if "sensor_min" in r and not any(z.get("sensor_restored")==r.get("sensor_initial",1024) for z in log):
            raise ValueError(f"{path}: sensor restoration not logged")
        if meta["rates"][r["cycle"]]!=r["mif"] or r["ticks"]<=0:
            raise ValueError(f"{path}: rate or charge mismatch")
        yield (meta["level"],meta["locked"],log[1]["ready"]),r

def avg(data):
    return sum(r["ticks"] for r in data)*9000/65536/sum(r["seconds"] for r in data)

def describe(data):
    phases=Counter((r["phase"],round(r["seconds"])) for r in data)
    duration=sum(r["seconds"] for r in data)
    def weighted(k):
        return sum(r[k]*r["seconds"] for r in data)/duration
    print(f'{duration:6.2f}s {avg(data):6.1f}mA {weighted("watts"):.3f}W',end="")
    if "sensor_min" in data[0]:
        print(f' max7={weighted("max7_pct"):.1f}% trans/s={sum(r["trans7"] for r in data)/duration:.1f}'
              f' sensor/s={sum(r["sensor_wakes"] for r in data)/duration:.2f}',end="")
    if all(r.get("cp_lock_ms") is not None for r in data):
        print(f' cp_lock={sum(r["cp_lock_ms"] for r in data)/duration/10:.1f}%',end="")
    if all("signals" in r for r in data):
        print(" signal reports="+str(sum(r["signals"] for r in data)),end="")
    if len({r["phase"] for r in data})==1 and data[0]["phase"]!="read":
        print(f' mean_run_p95={statistics.mean(r["p95"] for r in data):.2f}ms',end="")
        print(f' mean_run_p99={statistics.mean(r["p99"] for r in data):.2f}ms',end="")
        for k in ("renders","late","skipped","gaps25","late_flips"):
            print(f' {k}={sum(r[k] for r in data)}',end="")
    print()
    return phases

def report(paths):
    groups=defaultdict(list)
    setups=set()
    for path in paths:
        for setup,r in rows(path):
            setups.add((*setup,r.get("meters",""),r.get("scanout_test",False)))
            groups[r["mif"], r.get("sensor_min",0), r.get("reports",""), {"off":2,"on":1}.get(r.get("wifi"),0),r.get("c2",""),r.get("adaptive",""),r.get("usb",""),-r.get("gpu_floor",0)].append(r)
    if len(setups)!=1: raise ValueError("expected matching brightness / lock / render mode")
    reference=None
    for key,data in sorted(groups.items(),reverse=True):
        print("MIF kHz",key[0],"sensor",key[1] or "unchanged","reports",key[2] or "unchanged",
              "Wi-Fi power save",("unchanged","on","off")[key[3]],"C2",key[4] or "unchanged",*key[5:7],
              "GPU min", -key[7] or "unchanged")
        for phase in ("read","scroll","open","all"):
            subset=[r for r in data if phase=="all" or r["phase"]==phase]
            if not subset: continue
            print(f"{phase:7}",end=" ")
            mix=describe(subset)
        if reference is None:
            reference=(mix,avg(data))
        elif reference[0]==mix:
            print(f"delta vs first {avg(data)-reference[1]:+.1f} mA ({100*(avg(data)/reference[1]-1):+.1f}%)")
        else:
            print("unmatched phase mix")

if __name__=="__main__":
    report(sys.argv[1:])
