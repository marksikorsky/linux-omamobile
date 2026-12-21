#!/bin/bash
# In a network-isolated build container. Source and kernel output are read-only.
set -euo pipefail
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
board=arch/arm64/boot/dts/exynos/google
inc="$src/scripts/dtc/include-prefixes"
d=$(mktemp -d)
cd "$src"
echo "Linux $(git rev-parse --short HEAD) / $(grep -oE '#[0-9]+' "$build/include/generated/utsversion.h")"
for p in /nfc/0*.patch; do
    scripts/checkpatch.pl --terse --no-tree --no-signoff "$p"
done
git archive HEAD "$board/zumapro-komodo.dts" | tar -x -C "$d"
(cd "$d" && git apply --whitespace=error /nfc/01*.patch && git apply --check --whitespace=error /nfc/02*.patch)
# The working .dts also carries unrelated changes. Check and preserve them.
cp "$board/zumapro-komodo.dts" "$d/$board/"
compile_dt() {
    local name=$1
    clang -E -nostdinc -I "$src/include" -I "$inc" -I "$src/$board" -undef -D__DTS__ \
        -x assembler-with-cpp -o "$d/board.tmp" "$d/$board/zumapro-komodo.dts"
    local flags=(-b 0 -i "$src/$board" -i "$inc" -Wno-unique_unit_address \
        -Wno-unit_address_vs_reg -Wno-avoid_unnecessary_addr_size -Wno-alias_paths \
        -Wno-interrupt_map -Wno-simple_bus_reg)
    "$build/scripts/dtc/dtc" "${flags[@]}" -@ -o "/out/$name.dtb" "$d/board.tmp"
    "$build/scripts/dtc/dtc" "${flags[@]}" -o "/out/$name.raw" "$d/board.tmp"
}
cd "$d"
compile_dt base
cmp "/out/base.dtb" "$build/$board/zumapro-komodo.dtb"
git apply --whitespace=error /nfc/01-komodo-hsi2c9.patch
compile_dt bus
git apply --whitespace=error /nfc/02-komodo-nfc.patch
compile_dt nfc
echo "Komodo base, bus and disabled NFC DTBs built"
cd "$src"
for setting in CONFIG_EXYNOS_PMU=y CONFIG_EXYNOS_CLKOUT=y CONFIG_I2C_EXYNOS5=y \
    CONFIG_NFC=m CONFIG_NFC_NCI=m CONFIG_NFC_NXP_NCI=m CONFIG_NFC_NXP_NCI_I2C=m; do
    grep -Fxq "$setting" "$build/.config"
done
mkdir "$d/nxp"
cp drivers/nfc/nxp-nci/{Makefile,*.c,*.h} "$d/nxp/"
cp drivers/nfc/nxp-nci/{i2c.c,core.c} drivers/clk/samsung/clk-exynos-clkout.c /out/
python3 -B /nfc/check-vendor.py
lz4 -dcq /out/modules.lz4 | cpio --quiet -i --to-stdout lib/modules/st21nfc.ko > "$d/st21nfc.ko"
modinfo -F alias "$d/st21nfc.ko" | grep -Fx 'of:N*T*Cst,st21nfc'
grep -Fq 'regmap_reg_range(ZUMA_PAD_CTRL_NFC_CLK, ZUMA_PAD_CTRL_NFC_CLK)' drivers/soc/samsung/gs101-pmu.c
grep -Eq '#define ZUMA_PAD_CTRL_NFC_CLK[[:space:]]+0x3e84' drivers/soc/samsung/gs101-pmu.c
grep -Fq 'device_is_compatible(pdev, "st,st54l")' /out/core.c
grep -Fq 'nxp_nci_post_setup' /out/core.c
make -s -C "$build" M="$d/nxp" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror -j2 modules
for mod in nxp-nci nxp-nci_i2c; do
    echo "$mod"
    llvm-readelf -h "$d/nxp/$mod.ko" | grep 'Machine:.*AArch64'
done
modinfo -F alias "$d/nxp/nxp-nci_i2c.ko" | grep -Fx 'of:N*T*Cnxp,nxp-nci-i2c'
cd Documentation/devicetree/bindings
mkdir -p /out/schema
cp --parents soc/samsung/exynos-usi.yaml i2c/i2c-exynos5.yaml net/nfc/nxp,nci.yaml \
    pinctrl/samsung,pinctrl*.yaml pinctrl/pinctrl.yaml pinctrl/pincfg-node.yaml \
    pinctrl/pinmux-node.yaml clock/google,zumapro-clock.yaml serial/samsung_uart.yaml \
    serial/serial.yaml spi/samsung,spi.yaml spi/spi-controller.yaml /out/schema/
