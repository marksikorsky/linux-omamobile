#!/bin/bash
# Run only inside the offline build container with read-only kernel sources.
set -euo pipefail
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
board=arch/arm64/boot/dts/exynos/google
inc="$src/scripts/dtc/include-prefixes"
d=$(mktemp -d)
bus=/nfc/01-komodo-hsi2c9.patch
nfc=/nfc/02-komodo-nfc.patch
motor=/lab/02-komodo-haptics.patch
cd "$src"
echo "Linux $(git rev-parse --short HEAD) / $(grep -oE '#[0-9]+' "$build/include/generated/utsversion.h")"
scripts/checkpatch.pl --terse --no-tree --no-signoff "$motor"
git archive HEAD "$board/zumapro-komodo.dts" | tar -x -C "$d"
(cd "$d" && git apply --whitespace=error "$bus" "$nfc" "$motor")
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
cmp /out/base.dtb "$build/$board/zumapro-komodo.dtb"
git apply --whitespace=error "$bus" "$motor"
compile_dt haptics
git apply --whitespace=error "$nfc"
compile_dt combined
cp "$src/$board/zumapro-komodo.dts" "$board/"
git apply --whitespace=error "$bus" "$nfc" "$motor"
compile_dt reverse
cmp /out/combined.dtb /out/reverse.dtb
echo "Base matched. Combined DTB identical in either patch order."
cd "$src"
for setting in CONFIG_I2C_EXYNOS5=y CONFIG_FW_CS_DSP=m CONFIG_INPUT_FF_MEMLESS=m CONFIG_INPUT_CS40L26_VIBRA=m; do
    grep -Fxq "$setting" "$build/.config"
done
mkdir "$d/module"
cp drivers/input/misc/cs40l26-vibra.c "$d/module/"
cp drivers/input/misc/cs40l26-vibra.c drivers/i2c/busses/i2c-exynos5.c /out/
echo 'obj-m := cs40l26-vibra.o' > "$d/module/Makefile"
make -s -C "$build" M="$d/module" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror modules
mod="$d/module/cs40l26-vibra.ko"
llvm-readelf -h "$mod" | grep 'Machine:.*AArch64'
modinfo -F alias "$mod" | grep -Fx 'of:N*T*Ccirrus,cs40l26a'
modinfo -F parmtype "$mod" | grep -Fx 'max_buzz_ms:uint'
for fw in cs40l26.wmfw cs40l26.bin; do
    modinfo -F firmware "$mod" | grep -Fx "$fw"
    debugfs -R "dump /firmware/$fw /out/$fw" /out/vendor.img
    test -s "/out/$fw"
done
cd Documentation/devicetree/bindings
mkdir -p /out/schema
cp --parents input/cirrus,cs40l26.yaml soc/samsung/exynos-usi.yaml i2c/i2c-exynos5.yaml \
    pinctrl/samsung,pinctrl*.yaml pinctrl/pinctrl.yaml pinctrl/pincfg-node.yaml \
    pinctrl/pinmux-node.yaml clock/google,zumapro-clock.yaml serial/samsung_uart.yaml \
    serial/serial.yaml spi/samsung,spi.yaml spi/spi-controller.yaml /out/schema/
