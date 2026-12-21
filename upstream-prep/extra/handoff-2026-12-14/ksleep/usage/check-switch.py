#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Phone-local fallback test, without changes to the cellular plan or profiles."""
from pathlib import Path
import fcntl,json,os,subprocess,sys,time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import run as u
sys.path.insert(0,str(HERE.parent/"data064"))
import data_overlay
WIFI="wlp1s0"
CELL="rmnet0"
TOKEN=Path("/run/komodo-net-trial/pending")
now=time.monotonic
locks=[]

def call(*args,timeout=4):
    p=subprocess.run(args,timeout=timeout,capture_output=True,text=True,env=dict(os.environ,LC_ALL="C"))
    u.require(p.returncode==0,args[0]+" failed "+str(p.returncode))
    return p.stdout.strip()

def route():
    try: return json.loads(call("ip","-j","-4","route","get","1.1.1.1"))[0]["dev"]
    except RuntimeError: return None

def dns():
    return call("resolvectl","default-route",CELL).split()[-1]

def count():
    return [int(u.read("/sys/class/net/"+CELL+"/statistics/"+k+"_bytes")) for k in ("tx","rx")]

def wifi_back():
    if TOKEN.is_file() and TOKEN.read_text()==os.environ["INVOCATION_ID"]:
        call("nmcli","radio","wifi","on")
        u.require(call("nmcli","radio","wifi")=="enabled","wifi not re-enabled")
        TOKEN.unlink()
        u.emit(wifi_enabled=True)

def check(d,mark):
    u.require(not d.roaming_blocked() and d.paths.config()["data"].getboolean("roaming",False)
        and u.mark()==mark and u.read(u.DRM)=="Off" and u.read("/sys/devices/platform/cpif/modem_state")=="ONLINE"
        and int(u.read(u.BATTERY+"capacity"))>=18,"input or connection state changed")

def waitfor(dev,limit,d,mark):
    t=now()
    while now()-t<limit:
        check(d,mark)
        if route()==dev and dns()==("yes" if dev==CELL else "no"):
            u.emit(route=dev,settled_s=round(now()-t,2),cell_dns=dns())
            return
        time.sleep(.25)
    raise RuntimeError("route or DNS did not settle")

def test_path(dev,d,mark):
    check(d,mark)
    u.require(route()==dev,"route moved")
    before=count()
    t=now()
    call("resolvectl","query","--cache=no","--type=A","example.org",timeout=5)
    check(d,mark)
    response=call("curl","-q","--noproxy","*","-4","--max-time","6","-sfI","-o","/dev/null",
                  "-w","%{http_code}","https://example.org/",timeout=8)
    delta=[new-old for old,new in zip(before,count())]
    u.emit(transport=dev,https=response,seconds=round(now()-t,2),cell_bytes=delta)
    u.require(route()==dev and response=="200" and (dev!=CELL or min(delta)>0),"path verification failed")

def main():
    u.require(os.geteuid()==0 and os.getenv("INVOCATION_ID") and not TOKEN.exists()
              and not u.ARM.exists() and u.locked() and call("nmcli","radio","wifi")=="enabled","session")
    d=data_overlay.selected()
    for name in ("komodo-blank","zuma-test"):
        locks.append(open("/run/"+name+".lock","a"))
        fcntl.flock(locks[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    u.alarm_free()
    u.cameras_idle()
    call(str(HERE.parent/"phone_idle.py"))
    mark=u.mark()
    check(d,mark)
    u.require(route()==WIFI and dns()=="no" and "metric 700" in call("ip","-4","route","show","default","dev",CELL),
              "expected active cellular fallback")
    test_path(WIFI,d,mark)
    check(d,mark)
    with TOKEN.open("x") as f: f.write(os.environ["INVOCATION_ID"])
    try:
        call("nmcli","radio","wifi","off")
        waitfor(CELL,6,d,mark)
        test_path(CELL,d,mark)
    finally: wifi_back()
    waitfor(WIFI,40,d,mark)
    test_path(WIFI,d,mark)
    u.require(u.wireless()=="on","Wi-Fi power save")
    u.emit(complete=True)

if __name__=="__main__":
    if sys.argv[1:]==["--restore"]: wifi_back()
    else: main()
