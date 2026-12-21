#!/bin/bash
# One boot only. No change to the kernel image or to the initramfs.
set -euo pipefail
cd /var/lib/k1214/usage
slot=/dev/disk/by-partlabel/devinfo
[[ $(id -u) == 0 && -n $INVOCATION_ID && -f panel-once && ! -L panel-once ]]
from=$(cat panel-once)
rm panel-once
sync -f .
[[ $from != "$(cat /proc/sys/kernel/random/boot_id)" && $from =~ ^[[:xdigit:]-]{36}$ ]]
[[ $(uname -v) == '#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026' ]]
grep -Fx 'androidboot.slot_suffix = "_b"' /proc/bootconfig
komodo-bootctl check "$slot" b
echo '93e1a7419f7095108ca15414fdfa030442f8ddbdc957a1c2a84558993044b270  komodo_scan.ko'|sha256sum -c -
test "$(stat -c %u:%a komodo_scan.ko)" = 0:644
test "$(cat /sys/class/power_supply/max77779-battery/capacity)" -gt 25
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
insmod ./komodo_scan.ko stage=2 max_refresh=60 fbdev=1 screen_off=1
test "$(basename "$(readlink -f "$d/driver")")" = gs-decon-lab
test "$(cat "$d/driver_override")" = '(null)'
test "$(cat "$d/idle_scanout")" = 0
test "$(cat /sys/class/graphics/fb0/name)" = gs-decondrmfb
panel_frames
echo 'Panel trial available until reboot'
