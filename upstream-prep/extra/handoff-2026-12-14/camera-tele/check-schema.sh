#!/bin/bash
# Compare without -@ so incidental debug phandle renumbering cannot hide errors.
set -euo pipefail
cd "$1"
check_dt() {
    local tree=$1
    dt-validate -s schema -l 'exynos-usi:i2c-exynos5:google,gs201-csis:google,zumapro-clock' \
        "$tree" >"$tree.report" 2>&1
    sed "s|^$tree:|board:|" "$tree.report" >"$tree.norm"
}
for name in komodo tegu comet; do
    check_dt "$name-before.raw"
    check_dt "$name-after.raw"
    diff -u "$name-before.raw.norm" "$name-after.raw.norm"
done
check_dt fixture.raw
diff -u komodo-after.raw.norm fixture.raw.norm
check_dt invalid.raw
for node in usi@108800c0 i2c@10880000 csis@1c060000; do
    if ! grep -q "$node" invalid.raw.norm; then
        echo "Missing expected rejection: $node" >&2
        exit 1
    fi
done
echo "No additional schema diagnostics. Synthetic active graph checked, 3 invalid nodes rejected."
