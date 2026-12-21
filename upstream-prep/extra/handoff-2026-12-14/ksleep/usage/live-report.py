"""Compare supervised, service-controlled workloads, separated by panel mode."""
from collections import defaultdict
import sys
import statistics
from report import rows,avg

def summarize(files):
    groups=defaultdict(list)
    for p in files:
        for setup,r in rows(p):
            assert setup==("1341",True,"buffer") and r["adaptive"]=="installed"
            assert r["errors"]==0 and r["late_flips"]==0
            groups[bool(r.get("scanout_test")),r.get("meters",""),r["phase"],round(r["seconds"])].append(r)
    for key,rr in sorted(groups.items()):
        sec=sum(r["seconds"] for r in rr)
        print(key,round(sec,2),"s",round(avg(rr),2),"mA",
              "cp %",round(sum(r["cp_lock_ms"] for r in rr)/sec/10,1),
              "samples",[r["mA"] for r in rr],
              "hz",[r["scan"] for r in rr])
        if key[2]!="read":
            times=[r["first_ms"]+r.get("command_ms",0) for r in rr]
            print(" starts ms",[round(t,2) for t in times],"p95 mean",round(statistics.mean(r["p95"] for r in rr),2),
                  "frames, late, skipped, gaps",*(sum(r[k] for r in rr) for k in
                  ("renders","late","skipped","gaps25")))
if __name__=="__main__": summarize(sys.argv[1:])
