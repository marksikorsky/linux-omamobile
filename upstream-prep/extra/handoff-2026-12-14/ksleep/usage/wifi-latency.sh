#!/bin/bash
# Test only the local gateway, without logging network identifiers.
set -euo pipefail
export LC_ALL=C
dev=wlp1s0
current() { iw dev "$dev" get power_save | awk '{print $NF}'; }
[[ $(current) == off && $(cat /sys/class/net/$dev/operstate) == up ]]
gw=$(ip -4 route show default dev "$dev" |awk '/^default via /{print $3;exit}')
[[ $gw =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]
trap 'iw dev "$dev" set power_save off' EXIT
for state in off on; do
    iw dev "$dev" set power_save "$state"
    sleep 1
    [[ $(current) == "$state" ]]
    echo "power_save=$state"
    for period in 0.24 0.04; do
        echo "spacing=$period"
        ping -n -q -W 1 -I "$dev" -i "$period" -c 36 "$gw" |grep -E 'packets transmitted|rtt min'
    done
done
