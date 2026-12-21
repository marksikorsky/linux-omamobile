#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd /var/lib/k1214/usage
dest=/usr/local/libexec/komodo-panel
state=/var/lib/komodo-panel
units=/etc/systemd/system
bind=komodo-panel-bind.service
auto=komodo-panel-auto.service
prior=komodo-panel-idle.service
d=/sys/bus/platform/devices/19470000.display-controller
test "$(id -u)" = 0
if [[ $1 == remove ]]; then
    for s in "$bind" "$auto"; do cmp "$s" "$units/$s"; done
    for f in panel-auto.sh panel-bind.sh komodo_scan.ko; do cmp "$f" "$dest/$f"; done
    systemctl disable --now "$auto" "$bind"
    rm -f "$state"/{panel-once,.next-boot}
    rm "$units/$auto" "$units/$bind" "$dest"/{panel-auto.sh,panel-bind.sh,komodo_scan.ko}
    rmdir "$state" "$dest"
    systemctl daemon-reload
    exit 0
fi
[[ $1 == install && ! -e $dest && ! -e $state && ! -e $units/$bind && ! -e $units/$auto ]]
test ! -e /run/komodo-usage-state/owner.json
test "$(cat /sys/class/drm/card0-DSI-1/dpms)" = Off
test "$(cat "$d"/idle_scanout)" = 1
cmp "$prior" "/run/systemd/system/$prior"
systemctl is-active --quiet "$prior"
echo '93e1a7419f7095108ca15414fdfa030442f8ddbdc957a1c2a84558993044b270  komodo_scan.ko'|sha256sum -c -
echo 'c7dfbfac1579d28aa9d580f31efc0b64ab064e2869c5836ca93585e784533b2b  /sys/kernel/notes'|sha256sum -c -
for f in "$auto" "$bind" panel-auto.sh panel-bind.sh komodo_scan.ko; do
    [[ ! -L $f && $(stat -c %u:%a "$f") = 0:644 ]]
done
systemd-analyze verify "$PWD/$bind" "$PWD/$auto"
install -d -m 0755 "$dest"
install -d -m 0700 "$state"
install -m 0644 panel-auto.sh panel-bind.sh komodo_scan.ko "$dest/"
install -m 0644 "$bind" "$auto" "$units/"
systemctl daemon-reload
systemd-analyze verify "$bind" "$auto" sddm.service komodo-mif.service
systemctl stop "$prior"
trap 'systemctl disable --now "$auto" "$bind"; systemctl start "$prior"' ERR
systemctl start "$auto"
test "$(cat "$d"/idle_scanout)" = 1
systemctl stop "$auto"
test "$(cat "$d"/idle_scanout)" = 0
systemctl start "$auto"
test "$(cat "$d"/idle_scanout)" = 1
test "$(cat "$state/panel-once")" = "$(cat /proc/sys/kernel/random/boot_id)"
systemctl enable "$bind" "$auto"
systemd-analyze verify "$bind" "$auto" sddm.service komodo-mif.service
trap - ERR
rm "/run/systemd/system/$prior"
systemctl daemon-reload
systemctl is-enabled "$bind" "$auto"
systemctl is-active "$auto" komodo-mif
