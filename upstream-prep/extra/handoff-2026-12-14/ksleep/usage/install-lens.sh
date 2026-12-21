#!/bin/bash
# Staged override for the exact Komodo build. Never replace the packaged file.
set -euo pipefail
cd /var/lib/k1214/usage
release=7.3.0-rc6-omamobile-komodo+
[[ $(uname -r) == "$release" && $(uname -v) == '#11 SMP PREEMPT Wed Dec 16 22:15:41 UTC 2026' ]]
[[ $(tr -d '\000' </sys/firmware/devicetree/base/model) == 'Google Pixel 9 Pro XL' ]]
modbase=/lib/modules/$release
stock=$modbase/kernel/drivers/media/i2c/ak7375.ko.zst
override=$modbase/updates/ak7375.ko.zst
stock_hash=74e2eb3e718bc0719d2d619398fcd71c4465f6241e6b19eee0602459c7073a57
new_hash=fa0b40d1155fa93f370c7fc008303308be160c3fe103f8c3582fbf3e14392ae4
verify() {
    local actual
    actual=$(zstd -dcq "$1" |sha256sum|cut -d' ' -f1)
    [[ "$actual" == "$2" ]]
}
verify "$stock" "$stock_hash"
case "$1" in
    install)
        echo "$new_hash  ./ak7375.ko"|sha256sum -c -
        [[ ! -e $override && ! -L $override && $(modinfo -n ak7375) -ef $stock ]]
        [[ $(modinfo -F vermagic ./ak7375.ko) == "$(modinfo -F vermagic ak7375)" ]]
        diff -u <(modinfo -F alias ak7375) <(modinfo -F alias ./ak7375.ko)
        [[ ! -e $modbase/updates ]] && install -d -m755 "$modbase/updates"
        tmp=$(mktemp "$modbase/updates/.ak7375.XXXXXXXX")
        trap 'rm -f "$tmp"' EXIT
        zstd -qc ./ak7375.ko > "$tmp"
        chmod 644 "$tmp"
        verify "$tmp" "$new_hash"
        mv "$tmp" "$override"
        if ! depmod -a "$release" || [[ ! $(modinfo -n ak7375) -ef $override ]]; then
            rm -f "$override"
            depmod -a "$release"
            exit 1
        fi
        verify "$(modinfo -n ak7375)" "$new_hash"
        ;;
    rollback)
        verify "$override" "$new_hash"
        rm "$override"
        depmod -a "$release"
        [[ $(modinfo -n ak7375) -ef $stock ]]
        ;;
    *) exit 64 ;;
esac
modinfo -n ak7375
sync
