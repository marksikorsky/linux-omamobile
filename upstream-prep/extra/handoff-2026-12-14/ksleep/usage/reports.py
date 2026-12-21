"""Short opt-in trials of the installed sitd reporting profile on Wi-Fi."""
import json
import os
import socket
import struct
import subprocess
from pathlib import Path

def check_wifi():
    if Path("/sys/class/net/wlp1s0/operstate").read_text().strip()!="up":
        raise RuntimeError("Wi-Fi down")
    local_route=subprocess.check_output(["ip","-4","route","get","1.1.1.1"],timeout=1,text=True)
    if " dev wlp1s0 " not in local_route: raise RuntimeError("Wi-Fi is not primary")

def request(payload):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect("/run/omamobile-sit/socket")
        _,uid,_=struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=os.geteuid(): raise RuntimeError("unexpected peer")
        sock.sendall((json.dumps(payload)+"\n").encode())
        with sock.makefile("rb") as file:
            reply=json.loads(file.readline(65536))
    if not reply.get("ok"): raise RuntimeError("sitd rejected hint")
    return reply["result"]

def status():
    info=request(dict(action="power-status"))
    return info["screen_on"],int(info["indications"].get("0906",0))

def hint(on,seconds):
    answer=request(dict(action="screen-state",on=on,hold=seconds))
    if answer.get("following",True) is not True or answer.get("screen_on") is not on:
        raise RuntimeError("unexpected modem reporting state")

def restore():
    # End a lab hold, then allow sitd to follow the real display again.
    hint(Path("/sys/class/drm/card0-DSI-1/dpms").read_text().strip()=="On",1)
