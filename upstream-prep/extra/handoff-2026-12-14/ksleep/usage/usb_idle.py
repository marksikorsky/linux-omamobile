"""Temporarily enable DWC3 runtime PM only while unplugged. No PHY writes."""
from pathlib import Path
import time

DEVICE=Path("/sys/bus/platform/devices/11210000.usb")
CONTROL=DEVICE/"power/control"
STATUS=DEVICE/"power/runtime_status"
ONLINE=Path("/sys/class/power_supply/max77779-charger/online")

def read(p): return p.read_text().strip()

def need(cond):
    if not cond: raise RuntimeError("USB not in expected state")

def check_unplugged():
    ports=list(Path("/sys/class/udc").glob("*/state"))
    need(len(ports)==1 and read(ports[0])=="not attached" and read(ONLINE)=="0")

def check(eco):
    check_unplugged()
    need(read(CONTROL)==("auto" if eco else "on") and
         read(STATUS)==("suspended" if eco else "active"))

def preflight():
    check(False)
    need((DEVICE/"driver").resolve().name=="dwc3" and
         (DEVICE/"of_node/dr_mode").read_bytes()==b"peripheral\0" and
         read(DEVICE/"power/runtime_usage")=="1" and
         read(DEVICE/"power/runtime_active_kids")=="0")

def restore():
    if read(CONTROL)=="auto": CONTROL.write_text("on\n")
    need(read(CONTROL)=="on" and read(STATUS)=="active")

def switch(eco):
    if eco:
        check_unplugged()
        if read(CONTROL)!="auto":
            preflight()
            CONTROL.write_text("auto\n")
            for i in range(105):
                if read(STATUS)=="suspended": break
                check_unplugged()
                time.sleep(.1)
    else:
        restore()
    check(eco)
