#!/bin/bash
set -euo pipefail
cd /var/lib/k1214/usage
unit=komodo-mif.service
target=/usr/local/libexec/komodo-mif
dest=/etc/systemd/system/$unit
test "$(id -u)" = 0
test "$(stat -c %u .)" = 0
if [[ $1 == rollback ]]; then
    cmp "$unit" "$dest"
    for f in adaptive.py adaptive_service.py; do cmp "$f" "$target/$f"; done
    echo "5438d627d9679b86e0472727415364c9cc9bfae20e38872c163344bb44ecdad8  $target/komodo_mif.ko"|sha256sum -c -
    systemctl disable --now "$unit"
    test ! -d /sys/module/komodo_mif
    rm -f "$dest" "$target"/{komodo_mif.ko,adaptive.py,adaptive_service.py}
    rmdir "$target"
    systemctl daemon-reload
    exit 0
fi
[[ $1 == install && ! -e $dest && ! -L $dest && ! -e $target && ! -L $target ]]
for f in adaptive.py adaptive_service.py "$unit"; do
    [[ ! -L $f && $(stat -c %u:%a "$f") == 0:644 ]]
done
echo '5438d627d9679b86e0472727415364c9cc9bfae20e38872c163344bb44ecdad8  /run/komodo_mif.ko'|sha256sum -c -
systemd-analyze verify "$PWD/$unit"
install -d -m 0755 "$target"
install -m 0644 adaptive.py adaptive_service.py /run/komodo_mif.ko "$target/"
install -m 0644 "$unit" "$dest"
for f in adaptive.py adaptive_service.py; do cmp "$f" "$target/$f"; done
cmp /run/komodo_mif.ko "$target/komodo_mif.ko"
cmp "$unit" "$dest"
systemctl daemon-reload
