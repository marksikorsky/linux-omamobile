#!/bin/bash
set -euo pipefail
cd /var/lib/k1214/usage
u=/sys/bus/platform/devices/11210000.usb/power
d=/sys/kernel/tracing/instances/komodo-usb
exec 8>/run/komodo-blank.lock
exec 9>/run/zuma-test.lock
flock -n 8
flock -n 9
[[ $(cat /sys/class/drm/card0-DSI-1/dpms) == Off && ! -e /sys/module/zuma_sleep ]]
python3 -B -c 'import usb_idle as x, run as u; x.preflight();u.battery();u.reports.check_wifi();u.require(u.locked(),"lock")'
../phone_idle.py >/dev/null
mkdir "$d"
finish() {
  echo on > "$u/control"
  echo 0 > "$d/tracing_on"
  echo 0 > "$d/events/rpm/enable"
  grep '11210000.usb' "$d/trace" |cut -d: -f2- |head -24 || true
  rmdir "$d"
  echo "return" $(cat "$u"/{control,runtime_status,runtime_suspended_time})
}
trap finish EXIT
echo 64 > "$d/buffer_size_kb"
for f in "$d"/events/rpm/rpm_{return_int,idle,resume,suspend,status};do
    echo 'name == "11210000.usb"' >"$f/filter"
    echo 1 >"$f/enable"
done
echo auto > "$u/control"
for i in $(seq 1 15); do
    sleep 1
    [[ $(cat /sys/class/power_supply/max77779-charger/online) == 0 && $(cat /sys/class/drm/card0-DSI-1/dpms) == Off ]]
    echo "$i" $(cat "$u"/{control,runtime_status,runtime_enabled,runtime_usage,runtime_active_kids,runtime_suspended_time})
    if [[ $(cat "$u/runtime_status") == suspended ]];then sleep 1; break; fi
done
