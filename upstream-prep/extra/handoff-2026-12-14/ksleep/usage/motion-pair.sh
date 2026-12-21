#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd /var/lib/k1214/usage
panel=komodo-panel-auto.service
case "$1" in
    restore)
        [[ -n "$INVOCATION_ID" ]]
        trap 'systemctl start "$panel"' EXIT
        /usr/bin/python3 -IB run.py --restore
        exit ;;
    scroll) args=(--scrolling) ;;
    open) args=(--motion) ;;
    *) exit 2 ;;
esac
[[ ! -e /run/komodo-usage-state/owner.json && -e /run/komodo-panel-idle/owner ]]
systemctl is-active --quiet "$panel"
[[ $(cat /sys/class/drm/card*-*/dpms) == Off ]]
case "$2" in
    ABBA) rates=(1014000 845000 845000 1014000) ;;
    BAAB) rates=(845000 1014000 1014000 845000) ;;
    *) exit 2 ;;
esac
unit=komodo-usage-$(date +%H%M%S)
echo "$unit"
systemd-run --unit="$unit" --service-type=exec --property=RuntimeMaxSec=120 \
    --property=TimeoutStopSec=60 --property=KillMode=mixed \
    --property="ExecStartPre=/usr/bin/systemctl stop $panel" \
    --property='ExecStopPost=/usr/bin/bash /var/lib/k1214/usage/motion-pair.sh restore' \
    --working-directory=/var/lib/k1214/usage /usr/bin/python3 -IBu /var/lib/k1214/usage/run.py \
    "${args[@]}" --seconds 15 --meters awake "${rates[@]}"
