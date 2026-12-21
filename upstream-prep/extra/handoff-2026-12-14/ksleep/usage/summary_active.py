"""Combine repeated phases, retaining all post-reboot stock-report samples."""
from pathlib import Path
from statistics import mean
from report import avg, rows
import sys

def trial(result, key):
    return [r for _,r in rows(result/f"{key}.log")]

def stats(data,phase):
    r=[d for d in data if phase=="all" or d["phase"]==phase]
    t=sum(d["seconds"] for d in r)
    text=f"{phase:8} {len(r):2d} {t:7.2f}s {avg(r):6.1f}mA"
    if phase in ("open","scroll"):
        text+=f' renders={sum(d["renders"] for d in r)} skipped={sum(d["skipped"] for d in r)}'
        text+=f' late={sum(d["late"] for d in r)} gaps25={sum(d["gaps25"] for d in r)}'
        text+=f' mean_p95={mean(d["p95"] for d in r):.3f}'
    return text

def summarize(keys):
    result=Path(__file__).resolve().parent/"results"
    wifi=[r for key in keys for r in trial(result,key)]
    enabled=[r for r in wifi if r["wifi"]=="on"]
    base=[r for r in wifi if r["wifi"]=="off"]
    assert len(enabled)==len(base)==6*len(keys)
    subsequent=trial(result,"154357")+[r for r in trial(result,"154556") if r["reports"]=="standard"]
    for title,data in (("Wi-Fi PS off",base),("Wi-Fi PS on",enabled),
                       ("All current settings including first post-startup run",subsequent+enabled)):
        print(title)
        for phase in ("read","scroll","open","all"):
            print(stats(data,phase))
    print("Wi-Fi effect on matched mixed runs %.1f mA (%.1f%%)" % (avg(enabled)-avg(base),
                                                                 100*(avg(enabled)/avg(base)-1)))
if __name__=="__main__":
    if len(sys.argv)<2: raise SystemExit("give one or more Wi-Fi log numbers")
    summarize(sys.argv[1:])
