"""Pool the same mixed workload with the two passive PMIC selections."""
import sys,statistics
from report import rows,avg

def summarize(paths):
    cases=[(s,r) for p in paths for s,r in rows(p)]
    assert len({s for s,r in cases})==1
    for mode in ("stock","dynamic"):
        data=[r for s,r in cases if r["adaptive"]==mode]
        assert len(data)==len(paths)*6 and all(d["errors"]==0 for d in data)
        print(mode)
        for phase,sec in [("read",8),("scroll",8),("open",6),("all",0)]:
            rr=[r for r in data if phase=="all" or r["phase"]==phase]
            if sec:
                assert len(rr)==2*len(paths) and all(round(r["seconds"])==sec for r in rr)
            print(phase,round(avg(rr),2),"mA",round(sum(r["seconds"] for r in rr),1),"s",end=" ")
            if phase in ("scroll","open"):
                print("ms p95 mean",round(statistics.mean(r["p95"] for r in rr),2),
                      "first including pulse",[round(r["first_ms"]+r["command_ms"],2) for r in rr],
                      "frames/late/skipped/gaps25",*(sum(r[k] for r in rr)
                            for k in ("renders","late","skipped","gaps25")),end="")
            print()
if __name__=="__main__": summarize(sys.argv[1:])
