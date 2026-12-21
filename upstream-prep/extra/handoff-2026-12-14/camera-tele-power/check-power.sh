#!/bin/bash
# Offline host testing, no device access or persistent kernel build changes.
set -euo pipefail
cd "$(dirname "$0")"
: "${CAMERA_FW_DIR:?Set CAMERA_FW_DIR to the extracted IMX858 table directory}"
: "${STOCK_DT:=$HOME/komodo-work/stockdt}"
for f in "$STOCK_DT/dtbo.34.dtb" "$STOCK_DT/vendor.7.dtb" \
         "$CAMERA_FW_DIR"/imx858-{front,tele}.bin; do test -s "$f"; done
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
docker run --rm -i --network none --pull never -v komodo-work:/work:ro \
    -v "$PWD:/lab:ro" -v "$PWD/../camera-front:/front:ro" -v "$PWD/../camera-tele:/tele:ro" \
    -v "$CAMERA_FW_DIR/imx858-front.bin:/front.bin:ro" \
    -v "$CAMERA_FW_DIR/imx858-tele.bin:/tele.bin:ro" \
    -v "$out:/out" komodo-build:latest bash -euo pipefail <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
board=arch/arm64/boot/dts/exynos/google
driver=drivers/media/i2c/imx386.c
binding=Documentation/devicetree/bindings/media/i2c/sony,imx386.yaml
d=$(mktemp -d)
cd "$src"
echo "Kernel $(git rev-parse --short HEAD)"
files=("$driver" "$binding" drivers/clk/samsung/clk-zumapro.c include/dt-bindings/clock/google,zumapro.h
       "$board"/zumapro{.dtsi,-komodo.dts})
mkdir "$d/head" "$d/work"
git archive HEAD "${files[@]}" | tar -x -C "$d/head"
cp --parents "${files[@]}" "$d/work"
for tree in "$d/head" "$d/work"; do
    (cd "$tree"; git apply --whitespace=error /front/0*.patch /tele/0*.patch
     cp "$driver" before.c
     git apply --whitespace=error /lab/0*.patch)
done
for p in /lab/0*.patch; do
    scripts/checkpatch.pl --terse --no-tree --no-signoff "$p"
done
cd "$d/work"
python3 -B /lab/host-tests.py before.c "$driver"
cp "$driver" .
echo 'obj-m := imx386.o' > Makefile
make -s -C "$build" M="$PWD" ARCH=arm64 LLVM=1 W=1 modules
llvm-readelf -h -p .modinfo imx386.ko >module.info
grep 'Machine:.*AArch64' module.info
for compatible in sony,imx386 sony,imx712 sony,imx858 google,komodo-imx858-front google,komodo-imx858-tele; do
    grep -Fq "alias=of:N*T*C$compatible" module.info
done
echo "Five OF aliases OK"
compile_dt() {
    local name=$1 inc=$src/scripts/dtc/include-prefixes
    shift
    clang -E -nostdinc -I "$PWD/include" -I "$inc" -I "$src/$board" -undef -D__DTS__ "$@" \
        -x assembler-with-cpp -o "$d/board.tmp" "$board/zumapro-komodo.dts"
    "$build/scripts/dtc/dtc" -o "/out/$name.dtb" -b 0 -i "$src/$board" -i "$inc" \
        -Wno-unique_unit_address -Wno-unit_address_vs_reg -Wno-avoid_unnecessary_addr_size \
        -Wno-alias_paths -Wno-interrupt_map -Wno-simple_bus_reg -@ "$d/board.tmp"
}
compile_dt base
echo '#include "/lab/komodo-tele-test.dtsi"' >>"$board/zumapro-komodo.dts"
compile_dt disabled
compile_dt active -DKOMODO_SCHEMA_TEST
mkdir -p /out/schema/media/i2c /out/schema/leds
cp "$binding" /out/schema/media/i2c
cd "$src/Documentation/devicetree/bindings"
cp --parents media/video-interface*.yaml media/google,gs201-csis.yaml leds/leds-consumer.yaml \
    soc/samsung/exynos-usi.yaml i2c/i2c-exynos5.yaml serial/samsung_uart.yaml serial/serial.yaml \
    spi/samsung,spi.yaml spi/spi-controller.yaml /out/schema/
BUILD
dt-doc-validate -u "$out/schema" "$out/schema/media/i2c/sony,imx386.yaml"
python3 -B check-fixture.py "$STOCK_DT" "$out"
