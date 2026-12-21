# SPDX-License-Identifier: GPL-2.0-only
"""Real sitd dispatcher with a synthetic state, no modem client or user data."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

if os.geteuid() != 65534 or not Path("/.dockerenv").exists() or Path.cwd() != Path("/input"):
    raise SystemExit("use ./tests/check-phone-idle.sh")

import env  # isolate all paths in a new temporary directory before importing sitd
import paths
import service
import phone_idle as guard

OWNER = f"MainPID={os.getpid()}\nNRestarts=0\nActiveState=active\n"
BASE = ["sleep", "omamobile-komodo-modem", "", "block", 0, 47]
CALL = ["sleep", "Omamobile calls", "", "block", 1000, 48]
DELAY = ["sleep", "fixture", "", "delay", 0, 49]
ACTIVE = paths.RUN / "state.json"


def listing(*rows):
    return json.dumps(dict(type="a(ssssuu)", data=[list(rows)]))


class Probe(unittest.TestCase):
    def setUp(self):
        self.db = service.database(":memory:")
        self.addCleanup(self.db.close)
        self.svc = service.Service(Mock(spec=[]), self.db)
        self.svc.current_stage = "running"
        self.svc.radio = "on"
        self.svc.ims_state = "failed"
        self.svc.registration = Mock(return_value={})
        self.svc.dispatch = Mock(wraps=self.svc.dispatch)
        self.rows = listing(BASE, DELAY)
        self.identity = OWNER

        def fake_query(*args):
            if args == ("systemctl", "show", "-p", "MainPID", "-p", "ActiveState",
                        "-p", "NRestarts", "omamobile-sitd.service"):
                return self.identity
            self.assertEqual(args, ("busctl", "--system", "--json=short", "call",
                                    "org.freedesktop.login1", "/org/freedesktop/login1",
                                    "org.freedesktop.login1.Manager", "ListInhibitors"))
            return self.rows

        for obj, key, value in [(guard, "RUN", paths.RUN), (guard, "query", fake_query),
                                (service, "EMERGENCY", ()), (service, "EMERGENCY_NO_SIM", ())]:
            ctx = patch.object(obj, key, value)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.svc.publish()
        self.assertFalse((paths.RUN / "active.json").exists())
        self.assertTrue(str(paths.RUN).startswith("/tmp/"))
        self.path = paths.RUN / "socket"
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.server.close)
        self.server.bind(str(self.path))
        self.addCleanup(self.path.unlink)
        self.server.listen(1)
        self.server.settimeout(2)

    def read(self, custom=None):
        def serve():
            with self.server.accept()[0] as connection:
                if custom is None:
                    self.assertFalse(service.serve_one(self.svc, connection, {os.getuid()}))
                    self.svc.dispatch.assert_called_once_with({"action": "power-status"})
                    self.svc.dispatch.reset_mock()
                else:
                    custom(connection)

        with ThreadPoolExecutor(1) as workers:
            done = workers.submit(serve)
            try:
                return guard.snapshot()
            finally:
                done.result()

    def test_idle_and_prior_activity(self):
        stamp = self.read()
        self.assertRegex(stamp, r"^[0-9a-f]{64}$")
        self.svc.calls = {"prior": {"state": "terminated", "direction": "incoming"}}
        self.svc.indication_counts = {"0742": 19, "0906": 200}
        self.svc.registration.return_value = {"state": 2, "features": 3}
        self.svc.publish()
        state = json.loads(ACTIVE.read_text())
        self.assertTrue(state["modem"]["voice"] and state["modem"]["sms"])
        state["sms"]["unread"], state["updated"] = 5, 1
        ACTIVE.write_text(json.dumps(state))
        self.assertEqual(self.read(), stamp)

    def test_active_or_unknown_call(self):
        for state in ("ringing-in", "dialing", "active", "held", "unknown", None):
            self.svc.calls = {"fixture": {"state": state, "direction": "incoming"}}
            self.svc.publish()
            with self.subTest(state=state), self.assertRaises(ValueError):
                self.read()

    def test_call_sms_or_radio_transition(self):
        idle = self.read()
        for key in ("0d01", "0d04", "0d05", "010c", "010d", "0d1e", "0d20", "0802", "0804"):
            self.svc.indication_counts = {key: 1}
            with self.subTest(key=key):
                self.assertNotEqual(self.read(), idle)

    def test_inhibitors(self):
        for bad in (listing(BASE, CALL), listing(BASE, ["idle:sleep", "other", "", "block", 0, 13]),
                    listing(BASE, ["sleep", "other", "", "block-weak", 0, 13]),
                    listing(BASE, BASE), listing(DELAY), listing(), listing(BASE[:4] + [1, 47]),
                    listing(BASE[:4]), "{}", "not-json"):
            self.rows = bad
            with self.subTest(), self.assertRaises((TypeError, ValueError, KeyError)):
                guard.snapshot()
        self.svc.dispatch.assert_not_called()

    def test_service_changes(self):
        for bad in ("", OWNER.replace("active", "activating"), OWNER.replace("Restarts=0", "Restarts=1"),
                    OWNER.replace(str(os.getpid()), "0"), OWNER + "MainPID=99\n"):
            self.identity = bad
            with self.subTest(), self.assertRaises(ValueError):
                guard.snapshot()
        self.identity = OWNER.replace(str(os.getpid()), str(os.getpid() + 1))
        # Refuse a mismatched peer before sending anything to the socket.
        with self.assertRaises(ValueError):
            self.read(lambda c: self.assertEqual(c.recv(1), b""))

    def test_public_state_errors(self):
        state = json.loads(ACTIVE.read_text())
        for bad in ("", "{}", "!" * (guard.LIMIT + 1), json.dumps(dict(state, calls=None)),
                    json.dumps(dict(state, modem=dict(stage="ims", radio="on"))),
                    json.dumps(dict(state, modem=dict(stage="running", radio="unknown")))):
            ACTIVE.write_text(bad)
            with self.subTest(), self.assertRaises((ValueError, KeyError)):
                self.read()
        ACTIVE.unlink()
        with self.assertRaises(OSError):
            self.read()

    def test_invalid_local_reply(self):
        for data in (b"", b"{}\n", b'{"ok":false,"error":"never show this"}\n',
                     b'{"ok":true,"result":{"indications":{"0d01":true}}}\n',
                     b'{"ok":true,"result":{"indications":{"misspelled":0}}}\n',
                     b"!" * (guard.LIMIT + 1)):
            def send(c):
                self.assertEqual(c.recv(100), b'{"action":"power-status"}\n')
                c.sendall(data)
            with self.subTest(), self.assertRaises((OSError, ValueError, KeyError)):
                self.read(send)

    def test_sitd_stalled(self):
        # A synchronous operation busy in sitd is represented by silence.
        started = time.monotonic()
        with self.assertRaises(OSError):
            guard.snapshot()
        self.assertLess(time.monotonic() - started, 2.5)
        with self.server.accept()[0] as c:
            self.assertEqual(c.recv(100), b'{"action":"power-status"}\n')
            self.assertEqual(c.recv(100), b"")

    def test_cli_stamp_only(self):
        expected = self.read()
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["phone_idle.py"]), patch.object(os, "geteuid", return_value=0), \
                patch.object(guard, "counters", return_value=(0,) * len(guard.WATCH)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(guard.main(), 0)
            self.rows = listing(BASE, CALL)
            self.assertEqual(guard.main(), 1)
        self.assertEqual(out.getvalue(), expected + "\n")
        self.assertEqual(err.getvalue(), "")

    def test_no_output_on_failure(self):
        with patch.object(sys, "argv", ["phone_idle.py"]), patch.object(os, "geteuid", return_value=0):
            for error in (ValueError("private"), OSError("private"),
                          subprocess.TimeoutExpired("private", 1)):
                out = io.StringIO()
                with patch.object(guard, "snapshot", side_effect=error), contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(out):
                    self.assertEqual(guard.main(), 1)
                    self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
