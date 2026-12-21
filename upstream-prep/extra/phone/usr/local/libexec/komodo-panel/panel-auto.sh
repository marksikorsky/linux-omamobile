#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
d=/sys/bus/platform/devices/19470000.display-controller
sw=$d/idle_scanout
owner=/run/komodo-panel-idle/owner
state=/var/lib/komodo-panel
mif=/sys/module/komodo_mif/parameters
[[ $(id -u) == 0 && -n $INVOCATION_ID ]]
if [[ $1 == stop ]]; then
    if [[ -f $owner && $(cat "$owner") == "$INVOCATION_ID" && -f $sw ]]; then
        echo 0 >"$sw"
        test "$(cat "$sw")" = 0
        rm "$owner"
    fi
    exit 0
fi
[[ $1 == start && ! -e $owner && ! -e /run/komodo-usage-state/owner.json ]]
test "$(basename "$(readlink -f "$d/driver")")" = gs-decon-lab
test "$(cat "$sw")" = 0
test "$(cat /sys/module/komodo_scan/parameters/screen_off)" = 1
test "$(cat /sys/module/komodo_scan/parameters/max_refresh)" = 60
test "$(stat -c %u:%a "$state")" = 0:700
grep -Fx 'androidboot.slot_suffix = "_b"' /proc/bootconfig
komodo-bootctl check /dev/disk/by-partlabel/devinfo b
sha256sum /sys/kernel/notes | grep -Eq '^(c7dfbfac1579d28aa9d580f31efc0b64ab064e2869c5836ca93585e784533b2b|7761217a01e0081ad931814c14b639c711c17ec4577afe518a0bea54714a1f20) '
function ready_for_idle() {
    test -r "$mif/errors" && test "$(cat "$mif/errors")" = 0 &&
    test "$(cat "$mif/listening")" = Y &&
    systemctl is-active --quiet sddm.service &&
    grep -q 'Hyprland' /sys/kernel/debug/dri/0/clients &&
    awk '$1=="flips" && $2>=5 {good=1} END{exit !good}' "$d/stats"
}
for i in {1..66}; do
    if ready_for_idle; then break; fi
    sleep .5
done
ready_for_idle
function check_output() {
    grep -qx 'flip_timeouts 0' "$d/stats"
    grep -qx 'flips_late 0' "$d/stats"
    grep -qx 'refresh_hz 60' "$d/stats"
    grep -qx 'panel_asleep 0' "$d/stats"
}
check_output
echo "$INVOCATION_ID" >"$owner"
echo 1 >"$sw"
sleep .7
test "$(cat "$sw")" = 1
ready_for_idle
check_output
cd "$state"
if [[ -e panel-once ]]; then
    test "$(cat /proc/sys/kernel/random/boot_id)" = "$(cat panel-once)"
else
    umask 077
    cat /proc/sys/kernel/random/boot_id >.next-boot
    mv -f .next-boot panel-once
    sync -f .
fi
echo "Static frame pause active, authorized next boot"
