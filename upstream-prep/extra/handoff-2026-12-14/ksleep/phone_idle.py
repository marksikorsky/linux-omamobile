#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-2.0-only
"""Read-only precondition for the supervised Komodo sleep tests.

The tests write /sys/power/state directly. They must check other logind
blockers themselves. Keep the permanent modem block in place. Never ask
sitd for its private status or contact the radio.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import time

RUN = Path("/run/omamobile-sit")
# Incoming calls, call state, IMS registration, SMS and delivery reports
# (CS and IMS), radio changes and reset. Signal-strength reports are noise.
WATCH = ("0d01", "0d04", "0d05", "010c", "010d", "0d1e", "0d20", "0802", "0804")
LIMIT = 65536


def require(ok):
    if not ok:
        raise ValueError("telephony busy or unavailable")


def query(*argv):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=1.5, check=True)
    require(len(result.stdout) <= LIMIT)
    return result.stdout.decode("utf-8")


def check_inhibitors():
    result = json.loads(query("busctl", "--system", "--json=short", "call",
                              "org.freedesktop.login1", "/org/freedesktop/login1",
                              "org.freedesktop.login1.Manager", "ListInhibitors"))
    require(result["type"] == "a(ssssuu)")
    rows, = result["data"]
    require(isinstance(rows, list))
    modem_blocks = 0
    for row in rows:
        require(isinstance(row, list) and len(row) == 6)
        what, who, _, mode, uid, pid = row
        require(all(isinstance(v, str) for v in row[:4]) and
                type(uid) is int and uid >= 0 and type(pid) is int and pid > 0)
        if "sleep" not in what.split(":") or mode == "delay":
            continue
        # This is the existing, root-owned Komodo guard. Any other sleep
        # block, including the call card's, cancels the lab test.
        require((what, who, mode, uid) == ("sleep", "omamobile-komodo-modem", "block", 0))
        modem_blocks += 1
    require(modem_blocks == 1)


def owner():
    output = query("systemctl", "show", "-p", "MainPID", "-p", "ActiveState",
                   "-p", "NRestarts", "omamobile-sitd.service")
    lines = output.splitlines()
    require(len(lines) == 3 and "ActiveState=active" in lines and "NRestarts=0" in lines)
    pid, = re.findall(r"^MainPID=([1-9][0-9]*)$", output, re.M)
    return int(pid)


def counters(pid):
    # sitd serves one request at a time. A synchronous operation such as
    # sending an SMS can stall this local query. Never retry a timeout.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        deadline = time.monotonic() + 1
        sock.settimeout(1)
        sock.connect(str(RUN / "socket"))
        peer, uid, _ = struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(peer == pid and uid == os.geteuid())
        sock.sendall(b'{"action":"power-status"}\n')
        data = bytearray()
        while b"\n" not in data:
            remaining = deadline - time.monotonic()
            require(remaining > 0)
            sock.settimeout(remaining)
            chunk = sock.recv(4096)
            require(chunk and len(data) + len(chunk) <= LIMIT)
            data.extend(chunk)
    reply = json.loads(data)
    require(reply["ok"] is True)
    counts = reply["result"]["indications"]
    require(isinstance(counts, dict) and
            all(re.fullmatch("[0-9a-f]{4}", k) and type(v) is int and v >= 0
                for k, v in counts.items()))
    return tuple(counts.get(code, 0) for code in WATCH)


def snapshot():
    pid = owner()
    check_inhibitors()
    events = counters(pid)
    # Only this public, number-free call list. It is replaced on change,
    # so an old 'updated' timestamp on an idle phone is normal.
    with (RUN / "state.json").open("rb") as f:
        data = f.read(LIMIT + 1)
    require(len(data) <= LIMIT)
    state = json.loads(data)
    modem, calls = state["modem"], state["calls"]
    require(modem["stage"] == "running" and modem["radio"] == "on")
    require(isinstance(calls, list) and all(c["state"] == "terminated" for c in calls))
    # voice and sms denote availability, unread is history. These fields
    # do not indicate ongoing work. Return only an opaque comparison value.
    return hashlib.sha256(repr((pid, events)).encode("ascii")).hexdigest()


def main():
    try:
        require(os.geteuid() == 0 and len(sys.argv) == 1)
        print(snapshot())
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
