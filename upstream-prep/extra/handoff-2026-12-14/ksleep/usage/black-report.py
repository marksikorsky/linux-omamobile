"""An attribution test, entirely on black frames. Never count as normal use."""
from pathlib import Path
import sys,json
from statistics import mean
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from meter import decode
from report import avg

def report(path):
    data=[json.loads(s) for s in Path(path).read_text().splitlines() if s.startswith("{")]
    assert any(r.get("complete") for r in data)
    assert any(r.get("restored")=="Off" and r.get("mif")==421000 and r["timeouts"]==data[0]["miss"] for r in data)
    assert any(r.get("meter_released") for r in data) and data[-1]==dict(screen_off="1",masked=1)
    samples=[r for r in data if "paused" in r]
    assert ''.join(str(int(r["paused"])) for r in samples)==data[0]["plan"]
    for r in samples:
        assert r["fps"]==0 if r["paused"] else 58<r["fps"]<62
        rails={}
        for line in r['raw']:
            _,n,values=decode(line)
            assert abs(n/62.5-r["seconds"])<.35
            for key,(name,mw,_) in values.items():
                if key!="BUCKBOOST": rails[name]=mw
        r["power"]=rails
    print(path,data[0]["mode"])
    groups=[[r for r in samples if r["paused"]==paused] for paused in [False,True]]
    for paused,rr in zip((False,True),groups):
        assert len(rr)==2
        print("pause",paused,"mA",round(avg(rr),2),[r["mA"] for r in rr],"frames/s",[r["fps"] for r in rr])
    print("difference, mA",round(avg(groups[1])-avg(groups[0]),2))
    for name in sorted(samples[0]["power"]):
        before,after=[mean(r["power"][name] for r in g) for g in groups]
        if abs(before-after)>2 or name.startswith("VSYS_"):
            print(name,round(before,2),round(after,2),"mW delta",round(after-before,2))
for arg in sys.argv[1:]: report(arg)
