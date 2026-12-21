#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd /var/lib/k1214/standby
unit=komodo-standby.service
file=/etc/systemd/system/$unit
[[ $(id -u) == 0 ]]
case "$1" in
  remove)
    cmp "$unit" "$file"
    systemctl disable --now "$unit"
    systemctl is-active --quiet "$unit" && exit 1
    unlink "$file"
    systemctl daemon-reload
    exit ;;
  install)
    [[ ! -e $file && ! -L $file && ! -e /var/lib/komodo-standby/pending ]]
    for dir in .. . ../usage; do [[ $(stat -c %u:%a "$dir") == 0:755 && ! -L $dir ]]; done
    for f in "$unit" standby.py cp2_core.py cp2_rtc.py automatic.py policy.py; do
        [[ ! -L $f && $(stat -c %u:%a "$f") == 0:644 ]]
    done
    systemctl is-active --quiet komodo-panel-auto.service
    test "$(cat /sys/class/drm/card*-*/dpms)" = Off
    echo 'c7dfbfac1579d28aa9d580f31efc0b64ab064e2869c5836ca93585e784533b2b  /sys/kernel/notes'|sha256sum -c -
    systemd-analyze verify "$PWD/$unit"
    install -m 0644 "$unit" "$file"
    systemctl daemon-reload
    systemd-analyze verify "$unit"
    systemctl start "$unit"
    sleep 4
    systemctl is-active "$unit"
    systemctl enable "$unit"
    systemctl is-enabled "$unit" ;;
  *) exit 2 ;;
esac
