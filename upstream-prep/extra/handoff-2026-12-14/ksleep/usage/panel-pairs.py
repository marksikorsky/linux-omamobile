"""Validate and compare like-for-like 8 / 8 / 6 s installed service trials."""
import json,sys
from pathlib import Path
from statistics import mean
from report import rows,avg
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from meter import decode

def load(name):
    data=[json.loads(l) for l in Path(name).read_text().splitlines() if l.startswith("{")]
    assert data[0]["miss"]==0 and data[0]["initial"]=="Off"
    assert any(d.get("idle_scanout")=="0" for d in data)
    plan,=[r["panel_plan"] for r in data if "panel_plan" in r]
    assert plan in ("ABBA","BAAB")
    result=[]
    for setup,r in rows(name):
        assert setup==("1341",True,"buffer") and r["meters"]=="external"
        assert r["adaptive"]=="installed" and r["late_flips"]==0 and r["errors"]==0
        assert r["scanout_test"]==(plan[r["cycle"]]=="B")
        if r["phase"]!="read" or not r["scanout_test"]:
            assert 58<=r["scan"]<=62 and not r["masked"]
        else: assert r["scan"]<30
        assert r["pulse"]==(r["phase"]!="read")
        power={}
        for raw in r["raw"]:
            chip,count,rails=decode(raw)
            assert abs(count/62.5-r["seconds"])<.35
            power.update({k:mw for k,mw,_ in rails.values()})
        r["panel_mw"]=power["VSYS_PWR_DISPLAY"]
        r["radio_mw"]=sum(power["VSYS_PWR_"+k] for k in ("MODEM","RFFE","WLAN_BT"))
        result.append(r)
    assert [(r["cycle"],r["phase"],round(r["seconds"])) for r in result]==[
        (i,phase,t) for i in range(4) for phase,t in (("read",8),("scroll",8),("open",6))]
    return result

def main(paths):
    trials=[r for file in paths for r in load(file)]
    for phase in ("read","scroll","open","all"):
        before=None
        for idle in (False,True):
            rr=[r for r in trials if r["scanout_test"]==idle and phase in ("all",r["phase"])]
            sec=sum(r["seconds"] for r in rr)
            def mw(k): return round(sum(r[k]*r["seconds"] for r in rr)/sec,1)
            ma=avg(rr)
            print(phase,int(idle),round(sec,1),"s",round(ma,2),"mA","display",mw("panel_mw"),
                  "radio",mw("radio_mw"),"mW",end=" ")
            if before: print("delta",round(ma-before,1),round(100*(ma/before-1),1),"%",end="")
            before=ma
            print()
            if phase in ("scroll","open"):
                print("frames/late/skipped/gaps",*(sum(r[k] for r in rr) for k in
                      ("renders","late","skipped","gaps25")), "p95",round(mean(r["p95"] for r in rr),2),
                      "first ms",[round(r["first_ms"]+r["command_ms"],2) for r in rr])
if __name__=="__main__": main(sys.argv[1:])
