#!/bin/bash
# Install only. Decide whether to start and enable after validation.
set -euo pipefail
cd /var/lib/k1214/usage
unit=komodo-sensor-power.service
helper=/usr/local/libexec/komodo-sensor-power.py
dest=/etc/systemd/system/$unit
[[ $(id -u) == 0 && $(stat -c %u .) == 0 ]]
for src in sensor.py "$unit"; do
    [[ ! -L $src && $(stat -c %u:%a "$src") == 0:644 ]]
done
systemd-analyze verify "$PWD/$unit"
for path in "$helper" "$dest"; do
    [[ ! -e $path && ! -L $path ]] || { echo "Already present $path" >&2; exit 1; }
done
install -D -m 0644 sensor.py "$helper"
install -m 0644 "$unit" "$dest"
cmp sensor.py "$helper"
cmp "$unit" "$dest"
systemctl daemon-reload
