"""Report repeated scroll starts. Time is GL completion, not presentation."""
import sys
from statistics import mean
from report import rows

for path in sys.argv[1:]:
    data=[r for _,r in rows(path) if r["phase"]=="scroll"]
    print(path)
    for mode in ("stock","dynamic"):
        samples=[r for r in data if r["adaptive"]==mode]
        times=[round(r["first_ms"]+r.get("command_ms",0),3) for r in samples]
        print(mode,len(samples),"pulse",sum(int(r.get("pulse",False)) for r in samples),
              "starts low", sum(r["start_khz"]==546000 for r in samples),times,
              "mean %.3f" % mean(times),"late starts",sum(t>1000/60 for t in times),
              "rendered",sum(r["renders"] for r in samples),
              "late",sum(r["late"] for r in samples),"skipped",sum(r["skipped"] for r in samples),
              "max boost us",max(r["max_us"] for r in samples) if mode=="dynamic" else "-")
