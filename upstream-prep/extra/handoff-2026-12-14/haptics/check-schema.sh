#!/bin/bash
# Check the bus, controller, pins and their dependencies, not unrelated subtrees.
set -euo pipefail
cd "$1"
for tree in base haptics combined fixture invalid; do
    dt-validate -s schema -l 'cirrus,cs40l26:exynos-usi:i2c-exynos5:samsung,pinctrl:google,zumapro-clock' \
        "$tree.raw" > "$tree.report" 2>&1
    # The existing UART/SPI diagnostics dump child dictionaries with phandle numbers.
    sed -E "s|^$tree.raw:|board:|; /usi@111[cde]00c0|usi@155d00c0/s/False schema does not allow .*/False schema does not allow/" \
        "$tree.report" > "$tree.normal"
    if [[ $tree != invalid ]]; then
        if grep -E 'haptic-driver@43|i2c@10c90000|usi@10c900c0|hsi2c9-bus-pins|haptic-reset-pins' "$tree.normal"; then
            exit 1
        fi
        if [[ $tree != base ]]; then diff -u base.normal "$tree.normal"; fi
    fi
done
grep -q 'haptic-driver@43.*reset-gpios.*required' invalid.normal
echo "No additional schema diagnostics. Missing reset line rejected."
