#!/bin/bash
# Local opt-in only once the matching build is running and the panel has been verified.
set -euo pipefail
cd /var/lib/k1214/usage
case "$(uname -v)" in
    '#11 SMP PREEMPT Tue Dec 15 21:54:11 UTC 2026') test ! -e /sys/module/komodo_mif ;;
    '#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026') test -d /sys/module/komodo_scan ;;
    *) exit 1 ;;
esac
test "$(cat /sys/bus/platform/devices/19470000.display-controller/idle_scanout)" = 0
test "$(cat /sys/class/drm/card0-DSI-1/dpms)" = Off
test ! -e /sys/module/zuma_sleep
test ! -e /run/komodo-usage-state/owner.json
komodo-bootctl check /dev/disk/by-partlabel/devinfo b
unit=komodo-scanout-$(date +%H%M%S)
echo "$unit"
systemd-run --unit="$unit" --service-type=exec --property=RuntimeMaxSec=120 --property=TimeoutStopSec=12 \
  --property='ExecStopPost=/usr/bin/python3 -IB /var/lib/k1214/usage/check-scanout.py --restore' \
  --working-directory=/var/lib/k1214/usage /usr/bin/python3 -IBu /var/lib/k1214/usage/check-scanout.py "$@"
