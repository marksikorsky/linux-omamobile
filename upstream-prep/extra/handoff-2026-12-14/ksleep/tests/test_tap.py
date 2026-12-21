# SPDX-License-Identifier: MIT
"""Synthetic touch frames through the real detector and both key handlers."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

if (not __debug__ or os.getuid() != 65534 or not Path('/.dockerenv').exists()
        or Path.cwd() != Path('/lab') or Path('/dev/input').exists()):
    raise SystemExit('Use ./tests/check-tap.sh')

loader = importlib.machinery.SourceFileLoader('dt', 'bin/omamobile-doubletap')
dt = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(dt)


class Proximity:
    claimed_at = None

    def __init__(self, covered):
        self.covered = covered

    def claim(self):
        self.claimed_at = 1

    def near(self):
        return self.claimed_at is not None and self.covered

    def release(self):
        self.claimed_at = None


def tap(offset):
    # The TouchComm driver emits position before BTN_TOUCH at frame sync.
    frame = [(0, dt.EV_ABS, dt.ABS_MT_POSITION_X, 500),
             (0, dt.EV_ABS, dt.ABS_MT_POSITION_Y, 1000),
             (0, dt.EV_KEY, dt.BTN_TOUCH, 1), (0, 0, 0, 0),
             (65000, dt.EV_KEY, dt.BTN_TOUCH, 0), (65000, 0, 0, 0)]
    return b''.join(dt.EVENT.pack(10, offset + delta, kind, code, val)
                    for delta, kind, code, val in frame)


def replay(home, src, updated):
    shutil.copyfile(src, home / 'omamobile-keys')
    (home / 'omamobile-keys').chmod(0o700)
    connector = home / 'sys/class/drm/card0-DSI-1'
    cases = [
        ('mismatch', 2, 'Off', 'true', 'true', False, 'connected', updated),
        ('unknown', 2, 'Off', 'null', 'true', False, 'connected', updated),
        ('dark', 2, 'Off', 'false', 'true', False, 'connected', True),
        ('single', 1, 'Off', 'false', 'true', False, 'connected', False),
        ('pocket', 2, 'Off', 'true', 'true', True, 'connected', False),
        ('unlocked', 2, 'Off', 'true', 'false', False, 'connected', False),
        ('lit', 2, 'On', 'true', 'true', False, 'connected', False),
        ('unplugged', 2, 'Off', 'true', 'true', False, 'disconnected', False),
    ]
    for name, n, dpms, compositor, lock, covered, connected, wake in cases:
        os.environ.update(DPMS=compositor, LOCK=lock)
        (connector / 'dpms').write_text(dpms + '\n')
        (connector / 'status').write_text(connected + '\n')
        (home / 'calls').write_text('')
        reader, writer = os.pipe()
        with os.fdopen(writer, 'wb') as stream:
            stream.write(b''.join(tap(i * 200000) for i in range(n)))
        paths = [str(connector / 'dpms')]
        with patch.object(dt, 'dsi_dpms_paths', return_value=paths), contextlib.redirect_stdout(io.StringIO()):
            dt.watch(reader, Proximity(covered))  # closes reader
        actions = sorted((home / 'calls').read_text().splitlines())
        assert actions == (['lock wake', 'screen-on'] if wake else []), (src, name, actions)
    print(src, len(cases), 'expected outcomes')


with tempfile.TemporaryDirectory() as base:
    home = Path(base)
    os.environ.update(PATH=base + ':/usr/bin:/bin', XDG_RUNTIME_DIR=str(home / 'run'),
                      OMAMOBILE_KEYS_SYSFS=str(home / 'sys'), LOG=str(home / 'calls'))
    (home / 'sys/class/drm/card0-DSI-1').mkdir(parents=True)
    backlight = home / 'sys/class/backlight/panel'
    backlight.mkdir(parents=True)
    (backlight / 'bl_power').write_text('0\n')
    for name, script in {
        'hyprctl': """printf '[{"dpmsStatus": %s}]\\n' "$DPMS" """,
        'omarchy-hw-display': 'echo panel',
        'brightnessctl': 'echo 2083',
        'omarchy-brightness-display': 'echo "screen-$1" >>"$LOG"',
        'omarchy-shell': 'if [[ $* == "lock isLocked" ]]; then echo "$LOCK"; else echo "$*" >>"$LOG"; fi',
    }.items():
        (home / name).write_text('#!/bin/bash\n' + script + '\n')
        (home / name).chmod(0o700)
    replay(home, 'old-keys', updated=False)
    replay(home, 'bin/omamobile-keys', updated=True)
