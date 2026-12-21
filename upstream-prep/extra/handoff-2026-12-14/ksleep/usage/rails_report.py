"""Decode raw measurement windows using the board-specific scaling factors."""
import json, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from meter import decode

for line in Path(sys.argv[1]).read_text().splitlines():
    if not line.startswith("{"):
        print(line[:140])
        continue
    r=json.loads(line)
    if "raw" not in r:
        print(r)
        continue
    values={}
    if "meters" in r:
        r.update(lit=True,mode=str((r["mif"],r.get("c2","unchanged"),r["phase"])),
                 sec=r["seconds"],volts=1000*r["watts"]/r["mA"],frames=round(r["scan"]*r["seconds"]))
    for raw in r["raw"]:
        chip,n,table=decode(raw)
        assert abs(n/62.5 - r["sec"])<.35
        for rail,(name,mw,ignore) in table.items():
            if rail!="BUCKBOOST": values[name]=round(mw,1)
    print("ON" if r["lit"] else "OFF", r["mode"],r["sec"],r["mA"],"mA",
          round(r["volts"]*r["mA"]),"mW",r["frames"],"frames",r["flips"],"flips")
    print("mW",dict(sorted(values.items(),key=lambda v:-v[1])))
