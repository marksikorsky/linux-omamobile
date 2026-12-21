"""Compare time-matched external power or internal rails, never add nested converters."""
import sys
from pathlib import Path
from collections import defaultdict
from report import rows,avg

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from meter import decode

def summarize(paths):
    groups=defaultdict(list)
    for path in paths:
        for setup,r in rows(path):
            key=(setup,r["meters"],r.get("c2",""),r["mif"],r.get("reports",""),r.get("adaptive",""),r.get("usb",""),r.get("sensor_min",0),r.get("gpu_floor",0),r.get("scanout_test",False),r["phase"])
            rails={}
            for raw in r["raw"]:
                chip,n,table=decode(raw)
                assert abs(n/62.5 - r["seconds"])<.35
                for rail,(name,mw,omitted) in table.items():
                    if rail!="BUCKBOOST": rails[name]=mw
            r["rails"]=rails
            groups[key].append(r)
    for k,data in sorted(groups.items()):
        duration=sum(r["seconds"] for r in data)
        w={name:sum(r["seconds"]*r["rails"][name] for r in data)/duration
           for name in data[0]["rails"]}
        power=sum(r["watts"]*r["seconds"] for r in data)/duration
        print(k, f"{duration:.1f}s {avg(data):.2f}mA {power*1000:.0f}mW")
        print(" ".join(f"{name}={mw:.1f}" for name,mw in sorted(w.items(),key=lambda x:-x[1]) if mw>10))
        if "VSYS_PWR_MODEM" in w:
            radio=sum(w[key] for key in ("VSYS_PWR_MODEM","VSYS_PWR_RFFE","VSYS_PWR_WLAN_BT"))
            print("radio rails",round(radio),"mW, remainder (diagnostic only)",round(power*1000-radio),"mW")
if __name__=="__main__": summarize(sys.argv[1:])
