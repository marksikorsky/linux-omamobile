#!/bin/bash
# For a verified #8 trial only. Install the unit under /run, never enable it.
set -euo pipefail
cd /var/lib/k1214/usage
d=/sys/bus/platform/devices/19470000.display-controller
file="$d/idle_scanout"
owned=/run/komodo-panel-idle/owner
[[ $(id -u) == 0 && -n $INVOCATION_ID && $(basename "$(readlink -f "$d/driver")") == gs-decon-lab ]]
if [[ $1 == stop ]]; then
    if [[ -f $owned && $(cat "$owned") == "$INVOCATION_ID" ]]; then
        echo 0 >"$file"
        test "$(cat "$file")" = 0
        rm "$owned"
    fi
    exit 0
fi
[[ $1 == start && ! -e $owned && ! -e /run/komodo-usage-state/owner.json ]]
test "$(cat "$file")" = 0
test "$(cat /sys/module/komodo_mif/parameters/errors)" = 0
test "$(cat /sys/module/komodo_mif/parameters/lease)" = 0
test "$(cat /sys/module/komodo_scan/parameters/screen_off)" = 1
test "$(cat /sys/module/komodo_scan/parameters/max_refresh)" = 60
test "$(cat /sys/module/clk_acpm/parameters/mif_khz)" = 421000
grep -Fx 'androidboot.slot_suffix = "_b"' /proc/bootconfig
komodo-bootctl check /dev/disk/by-partlabel/devinfo b
grep -qx 'trigger_masked 1' "$d/stats"
grep -qx 'flip_timeouts 0' "$d/stats"
grep -qx 'flips_late 0' "$d/stats"
grep -qx 'refresh_hz 60' "$d/stats"
python3 -B - <<'PY'
import run
run.alarm_free()
run.cameras_idle()
run.require(run.locked() and run.read(run.DRM)=="Off","waiting for normal blank display")
PY
echo "$INVOCATION_ID" >"$owned"
echo 1 >"$file"
test "$(cat "$file")" = 1
echo "Static display transfer pause enabled until service stop or reboot"
