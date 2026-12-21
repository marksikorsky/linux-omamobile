"""Validate and report lock-screen power by exact OLED setting."""
from pathlib import Path
import sys,json
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from meter import decode

def report(file):
    rows=[json.loads(s) for s in Path(file).read_text().splitlines() if s.startswith("{")]
    assert any(r.get("complete") for r in rows)
    assert any(r.get("final_level")=="1341" for r in rows)
    assert any(r.get("restored")=="Off" and not r["timeouts"] for r in rows)
    assert any(r.get("meter_released") for r in rows)
    if any(r.get("panel") for r in rows):
        assert any(r.get("idle_scanout")=="0" for r in rows)
        assert all(r["fps"]<10 for r in rows if "fps" in r)
    print("lux", [r["lux"] for r in rows if "lux" in r])
    for val in ("1341","720"):
        a=[r for r in rows if r.get("level")==val]
        assert len(a)==2
        total=sum(r["sec"] for r in a)
        for r in a:
            r["rails"]={}
            for line in r["raw"]:
                _,n,m=decode(line)
                assert abs(n/62.5-r["sec"])<.35
                for key,(name,power,flag) in m.items(): r["rails"][name]=power
        def mw(name):return round(sum(r["rails"]["VSYS_PWR_"+name]*r["sec"] for r in a)/total,1)
        print("brightness",val, "mA",round(sum(r["ticks"] for r in a)*9000/65536/total,2),
              "mW",[(n,mw(n)) for n in ("DISPLAY","MODEM","WLAN_BT","RFFE")],
              "mA trials",[(r["mA"],r["start"],r["end"],r["flips"]) for r in a])
for f in sys.argv[1:]: report(f)
