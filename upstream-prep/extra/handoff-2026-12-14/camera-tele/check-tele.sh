#!/bin/bash
# Host-only. Source, build tree and patch inputs stay read-only.
set -euo pipefail
cd "$(dirname "$0")"
: "${FACTORY_ZIP:=$HOME/komodo-work/stock/komodo-cp4a.261105.040.a1-factory-ef15b7ca.zip}"
: "${ELF_PY:=python3}" "${DT_PY:=python3}"
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
"$DT_PY" -B read-stock.py "$FACTORY_ZIP" "$out"
docker run -i --rm --network none --pull never -v komodo-work:/work:ro \
    -v "$PWD:/tele:ro" -v "$PWD/../camera-front:/front:ro" \
    -v "$out:/out" komodo-build:latest bash -euo pipefail <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
board=arch/arm64/boot/dts/exynos/google
driver=drivers/clk/samsung/clk-zumapro.c
hdr=include/dt-bindings/clock/google,zumapro.h
d=$(mktemp -d)
cd "$src"
lz4 -dq /out/modules.lz4 /tmp/ramdisk.cpio
cpio --quiet -i --to-stdout 'lib/modules/cmupmucal.ko' </tmp/ramdisk.cpio >/out/cmupmucal.ko
test -s /out/cmupmucal.ko
echo "Kernel $(git rev-parse --short HEAD)"
git apply --check /tele/0*.patch
for p in /tele/0*.patch; do
    scripts/checkpatch.pl --terse --no-tree --no-signoff "$p"
done
git archive HEAD "$driver" "$hdr" "$board/zumapro.dtsi" | tar -x -C "$d"
(cd "$d" && git apply --check /tele/0*.patch)
cp --parents "$hdr" "$driver" "$board"/zumapro{.dtsi,-komodo.dts,-comet.dts,-tegu.dts} "$d/"
cp "$src/drivers/regulator/slg51002-regulator.c" /out/
cd "$d"
git apply --whitespace=error /tele/0*.patch
cp "$driver" .
cat > Makefile <<MAKE
obj-y := clk-zumapro.o
ccflags-y := -include $d/$hdr -I$src/drivers/clk/samsung
MAKE
make -s -C "$build" M="$d" ARCH=arm64 LLVM=1 W=1 clk-zumapro.o
llvm-readelf -h clk-zumapro.o | grep 'Machine:.*AArch64'
cp clk-zumapro.o /out/
compile_dt() {
    local tree=$1 name=$2 kind=$3 inc="$src/scripts/dtc/include-prefixes"
    clang -E -nostdinc -I "$tree/include" -I "$inc" -I "$src/$board" -undef -D__DTS__ \
        -x assembler-with-cpp -o "$d/board.tmp" "$tree/$board/zumapro-$name.dts"
    local flags=(-b 0 -i "$src/$board" -i "$inc" -Wno-unique_unit_address \
        -Wno-unit_address_vs_reg -Wno-avoid_unnecessary_addr_size \
        -Wno-alias_paths -Wno-interrupt_map -Wno-simple_bus_reg)
    "$build/scripts/dtc/dtc" -o "/out/$name-$kind.dtb" "${flags[@]}" -@ "$d/board.tmp"
    # Without debug symbols the three new unreferenced nodes don't change
    # any existing phandles. Compare every original property and node.
    "$build/scripts/dtc/dtc" -o "/out/$name-$kind.raw" "${flags[@]}" "$d/board.tmp"
}
for name in komodo tegu comet; do
    compile_dt "$src" "$name" before
    compile_dt "$d" "$name" after
done
cmp "$build/$board/zumapro-komodo.dtb" /out/komodo-before.dtb
git apply /front/03-komodo-front.patch
compile_dt "$d" komodo front
cd "$src/Documentation/devicetree/bindings"
mkdir /out/schema
cp --parents soc/samsung/exynos-usi.yaml i2c/i2c-exynos5.yaml leds/leds-consumer.yaml \
    media/google,gs201-csis.yaml media/video-interface*.yaml clock/google,zumapro-clock.yaml \
    serial/samsung_uart.yaml serial/serial.yaml spi/samsung,spi.yaml spi/spi-controller.yaml \
    /out/schema/
BUILD
"$ELF_PY" -B check-clocks.py "$out/cmupmucal.ko" "$out"
"$DT_PY" -B check-board.py "$out" "${GS_SRC:-$HOME/komodo-work/downloads/google-gs/gs}"
./check-schema.sh "$out"
