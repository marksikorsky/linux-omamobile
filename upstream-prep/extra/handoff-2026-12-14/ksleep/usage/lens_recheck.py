"""Reconcile an idle AK7375's PM state using only its standard runtime PM policy."""
from pathlib import Path
import fcntl, os, sys, time, subprocess
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import run as u

def count(votes,key):
    rows=[int(s.split()[1]) for s in votes.splitlines() if s.split() and s.split()[0]==key]
    u.require(len(rows)==1, "missing supply "+key)
    return rows[0]

def snapshot(dev):
    p=Path("/sys/bus/i2c/devices")/dev
    u.require((p/"driver").resolve()==Path("/sys/bus/i2c/drivers/ak7375") and
              (p/"of_node/omamobile,powered-with-sensor").exists(),"unrecognized lens")
    fields=[u.read(p/"power"/s) for s in ("control","runtime_status","runtime_usage","runtime_enabled")]
    u.require(fields==["auto","suspended","0","enabled"],"lens busy")
    supplies=Path("/sys/kernel/debug/regulator/regulator_summary").read_text()
    return [count(supplies,dev+"-"+v) for v in ("vdd","vio")]

def main():
    u.require(os.uname().version.startswith("#11 ") and os.getenv("INVOCATION_ID") and
              Path("/sys/firmware/devicetree/base/model").read_bytes().rstrip(b"\0")==b"Google Pixel 9 Pro XL",
              "wrong board")
    locks=[]
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    u.alarm_free()
    subprocess.run(["./phone_idle.py"],cwd=HERE.parent,check=True,timeout=4,stdout=subprocess.DEVNULL)
    stamp=u.mark()
    u.require(u.locked() and not u.ARM.exists(),"session in use")
    for dev in ("0-000f","3-000c"):
        u.guards({"inputs":stamp},False)
        u.cameras_idle()
        u.require(u.read(u.DRM)=="Off","display on")
        before=snapshot(dev)
        u.emit(idle_lens=dev,before=before)
        if before==[0,0]: continue
        u.require(before==[1,1],"unexpected votes")
        path=Path("/sys/bus/i2c/devices")/dev/"power/control"
        try:
            u.write(path,"on")
        finally:
            u.write(path,"auto")
        time.sleep(.6)
        after=snapshot(dev)
        u.emit(idle_lens=dev,after=after)
        u.require(after==[0,0],"still powered")
if __name__=="__main__": main()
