"""Compare identical DPMS-on lock-screen trials using the integrated battery counter."""
import sys,json
from pathlib import Path
from report import avg

def load(path):
    data=[json.loads(line) for line in Path(path).read_text().splitlines() if line.startswith("{")]
    assert any(r.get("complete") for r in data)
    assert data[0]["level"]=="1341" and data[-2].get("idle_scanout")=="0"
    assert data[-1]==dict(restored="Off",mif=421000,timeouts=data[0]["miss"])
    rows=[r for r in data if "idle" in r]
    assert [r["idle"] for r in rows] in ([False,True,True,False],[True,False,False,True])
    for r in rows:
        assert r["ticks"]>0 and r["seconds"]>=15
        assert 0<=r["transfers"]<30 if r["idle"] else 58<r["transfers"]<62
    return rows

if __name__=="__main__":
    rows=[r for p in sys.argv[1:] for r in load(p)]
    x,y=[[r for r in rows if r["idle"]==enabled] for enabled in [False,True]]
    for group in (x,y):
        print("pause",group[0]["idle"],"s",round(sum(r["seconds"] for r in group),1),
              "mA",round(avg(group),1),"samples",[r["mA"] for r in group],
              "transfers/s",[r["transfers"] for r in group],"flips",[r["flips"] for r in group])
    print("delta mA",round(avg(y)-avg(x),1),"percent",round((avg(y)/avg(x)-1)*100,1))
