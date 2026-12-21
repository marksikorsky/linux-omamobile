#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Consume the authorization for exactly this boot. Only a working desktop
# and verified panel-idle service may authorize the next one.
set -euo pipefail
cd /var/lib/komodo-panel
slot=/dev/disk/by-partlabel/devinfo
[[ $(id -u) == 0 && -n $INVOCATION_ID && -f panel-once && ! -L panel-once ]]
from=$(cat panel-once)
[[ $from != "$(cat /proc/sys/kernel/random/boot_id)" && $from =~ ^[[:xdigit:]-]{36}$ ]]
[[ $(uname -v) == '#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026' || $(uname -v) == '#13 SMP PREEMPT Thu Dec 17 01:20:36 UTC 2026' ]]
sha256sum /sys/kernel/notes | grep -Eq '^(c7dfbfac1579d28aa9d580f31efc0b64ab064e2869c5836ca93585e784533b2b|7761217a01e0081ad931814c14b639c711c17ec4577afe518a0bea54714a1f20) '
cd /usr/local/libexec/komodo-panel
grep -Fx 'androidboot.slot_suffix = "_b"' /proc/bootconfig
komodo-bootctl check "$slot" b
echo '93e1a7419f7095108ca15414fdfa030442f8ddbdc957a1c2a84558993044b270  komodo_scan.ko'|sha256sum -c -
test "$(stat -c %u:%a komodo_scan.ko)" = 0:644
# Do not change the driver during a low-battery boot.
if [[ $(cat /sys/class/power_supply/max77779-battery/capacity) -lt 15 ]]; then exit 0; fi
test "$(cut -d. -f1 /proc/uptime)" -lt 60
d=/sys/bus/platform/devices/19470000.display-controller
dev=/sys/kernel/debug/dri/0
test "$(basename "$(readlink -f "$d/driver")")" = gs-decon
test "$(cat "$d/driver_override")" = '(null)'
if compgen -G "$d/consumer:*" >/dev/null; then exit 2; fi
test "$(cat /sys/class/graphics/fb0/name)" = gs-decondrmfb
test "$(cat /sys/module/clk_acpm/parameters/mif_khz)" = 2028000
test ! -e /sys/module/komodo_mif
function panel_frames() {
    test "$(cat /sys/class/drm/card0-DSI-1/dpms)" = On
    grep -qx 'trigger_masked 0' "$d/stats"
    grep -qx 'refresh_hz 60' "$d/stats"
    grep -qx 'flip_timeouts 0' "$d/stats"
    before=$(awk '/^frame_done /{print $2}' "$d/stats")
    sleep .25
    after=$(awk '/^frame_done /{print $2}' "$d/stats")
    echo "frame completions $before -> $after"
    (( after - before >= 12 ))
}
panel_frames
test "$(cat "$dev/internal_clients")" = fbdev
test "$(wc -l < "$dev/clients")" -eq 1
test -c /dev/fb0 && test -c /dev/dri/card0
if fuser -s /dev/fb0 /dev/dri/card0; then exit 3; fi
test "$(wc -l < "$dev/clients")" -eq 1
echo 'No external DRM or framebuffer users'
rm /var/lib/komodo-panel/panel-once
sync -f /var/lib/komodo-panel
insmod ./komodo_scan.ko stage=2 max_refresh=60 fbdev=1 screen_off=1
test "$(basename "$(readlink -f "$d/driver")")" = gs-decon-lab
test "$(cat "$d/driver_override")" = '(null)'
test "$(cat "$d/idle_scanout")" = 0
test "$(cat /sys/class/graphics/fb0/name)" = gs-decondrmfb
panel_frames
echo 'Driver ready, awaiting desktop confirmation'
