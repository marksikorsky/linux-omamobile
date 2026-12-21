"""Real KMS flips in response to compositor-local animations on the lock screen.
Timings include hyprctl start, rendering, submission and sampling interval.
"""
from pathlib import Path
import json
from statistics import mean
import sys

def read(path):
    rows=[json.loads(x) for x in Path(path).read_text().splitlines() if x.startswith("{")]
    assert rows[-1]==dict(restored="Off",mif=421000,timeouts=rows[0]["miss"])
    assert rows[-2]==dict(idle_scanout="0") and rows[-3]==dict(complete=True)
    assert rows[0]["level"]=="1341"
    tests=[r for r in rows[1:-3] if "idle" in r]
    assert all(r["rates"][-1]==421000 for r in rows if "blank_ms" in r)
    assert [r["idle"] for r in tests]==[False]*2+[True]*4+[False]*2
    assert all(r["late"]==0 and r["flips"]>=3 and r["done_ms"]>=r["flip_ms"] for r in tests)
    return tests

all_rows=[r for p in sys.argv[1:] for r in read(p)]
assert len({r.get("pulse",False) for r in all_rows})==1
for idle in (False,True):
    rows=[r for r in all_rows if r["idle"]==idle]
    print("pause",idle,"flips",sum(r["flips"] for r in rows),"transfers",sum(r["transfers"] for r in rows),
          "seconds",round(sum(r["seconds"] for r in rows),2))
    for k in ("flip_ms","done_ms"):
        print(k, [r[k] for r in rows], "mean",round(mean(r[k] for r in rows),1))
    print("max driver latency since boot, ms",max(r["max_us"] for r in rows)/1000)
