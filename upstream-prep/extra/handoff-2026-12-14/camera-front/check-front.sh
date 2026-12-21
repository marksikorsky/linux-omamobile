#!/bin/bash
# Host test only. The Linux source and build volumes are read-only.
set -euo pipefail
cd "$(dirname "$0")"
stock=${STOCK_DTBO:-$HOME/komodo-work/stockdt/dtbo.34.dtb}
fw=${FRONT_FW:?Set FRONT_FW to the locally extracted RGGB imx858-front.bin}
[[ -s $stock && -s $fw ]]
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
docker run --rm -i --pull=never --network=none -v komodo-work:/work:ro \
    -v "$PWD:/lab:ro" -v "$stock:/stock.dtb:ro" -v "$fw:/front.bin:ro" \
    -v "$out:/out" komodo-build:latest bash -euo pipefail <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
board=arch/arm64/boot/dts/exynos/google
sensor=drivers/media/i2c/imx386.c
media=Documentation/devicetree/bindings/media
binding=$media/i2c/sony,imx386.yaml
d=$(mktemp -d)
cd "$src"
echo "Kernel $(git rev-parse --short HEAD)"
git apply --check /lab/0*.patch
for p in /lab/0*.patch; do
    scripts/checkpatch.pl --terse --no-tree --no-signoff "$p"
done
mkdir -p "$d/head" "$d/working" /out/schema/media/i2c /out/schema/leds
git archive HEAD "$binding" "$sensor" "$board/zumapro-komodo.dts" | tar -x -C "$d/head"
cp --parents "$binding" "$sensor" "$board/zumapro-komodo.dts" "$d/working/"
cp "$media"/video-interface*.yaml "$media/google,gs201-csis.yaml" /out/schema/media/
cp Documentation/devicetree/bindings/leds/leds-consumer.yaml /out/schema/leds/
for dir in head working; do
    (cd "$d/$dir" && git apply --whitespace=error /lab/0*.patch)
done
cd "$d/working"
cp "$binding" /out/schema/media/i2c/
compile_dt() {
    local inc="$src/scripts/dtc/include-prefixes"
    clang -E -nostdinc -I "$inc" -I "$src/$board" -undef -D__DTS__ \
        -x assembler-with-cpp -o "$d/$2.tmp" "$1/$board/zumapro-komodo.dts"
    "$build/scripts/dtc/dtc" -o "/out/$2.dtb" -b 0 -i "$src/$board" -i "$inc" \
        -Wno-unique_unit_address -Wno-unit_address_vs_reg -Wno-avoid_unnecessary_addr_size \
        -Wno-alias_paths -Wno-interrupt_map -Wno-simple_bus_reg -@ "$d/$2.tmp"
}
compile_dt "$src" base
compile_dt "$d/working" front
cmp "$build/$board/zumapro-komodo.dtb" /out/base.dtb
for kind in old new; do
    file=$sensor
    flags=()
    if [[ $kind == old ]]; then file=$src/$sensor; else flags+=(-DFRONT); fi
    sed -n '/^static const struct {$/,/^static int imx386_power_on(/{ /^static int imx386_power_on(/!p; }
            /^static int imx386_power_on(/,/^}/p
            /^static int imx386_power_off(/,/^}/p' "$file" >"$d/power.h"
    gcc -std=gnu11 -Wall -Wextra -Werror -O2 -I"$d" "${flags[@]}" \
        /lab/test-power.c -o "$d/$kind"
    "$d/$kind" >"$d/$kind.txt"
done
grep '^legacy ' "$d/new.txt" >"$d/legacy.txt"
cmp "$d/old.txt" "$d/legacy.txt"
echo "Unchanged legacy traces: $(wc -l <"$d/legacy.txt")"
sed -n '/^#define IMX386_FW_MAGIC/,/^static const char .*imx386_supply_names/{
        /^static const char .*imx386_supply_names/!p; }' "$sensor" >"$d/mode-types.h"
sed -n '/^static int imx386_parse_regs(/,/^static unsigned int imx386_link_freq_index(/{
        /^static unsigned int imx386_link_freq_index(/!p; }' "$sensor" >"$d/modes.h"
gcc -std=gnu11 -Wall -Wextra -Werror -O2 -I"$d" /lab/test-modes.c -o "$d/modes"
"$d/modes"
python3 -B /lab/check-graph.py "$d/new.txt"
cp /out/front.dtb /out/missing-sw1.dtb
fdtput -d /out/missing-sw1.dtb "$(fdtget /out/front.dtb /__symbols__ cam_front)" sw1-supply
mkdir "$d/module"
cp "$sensor" "$d/module/"
echo "obj-m := imx386.o" >"$d/module/Makefile"
make -s -C "$build" ARCH=arm64 LLVM=1 W=1 M="$d/module" modules
llvm-readelf -h -p .modinfo "$d/module/imx386.ko" >"$d/info"
grep 'Machine:.*AArch64' "$d/info"
for compatible in sony,imx386 sony,imx712 sony,imx858 google,komodo-imx858-front; do
    grep -Fq "alias=of:N*T*C$compatible" "$d/info"
done
echo "arm64 module and four OF aliases OK"
BUILD
if command -v dt-doc-validate >/dev/null && command -v dt-validate >/dev/null; then
    dt-doc-validate -u "$out/schema" "$out/schema/media/i2c/sony,imx386.yaml"
    for tree in base front; do
        dt-validate -s "$out/schema" -l 'sony,imx386:google,gs201-csis' \
            "$out/$tree.dtb" >"$out/$tree.report" 2>&1
        # Adding the front endpoint renumbers phandles. check-graph.py
        # verified every phandle and index on these PHY lists.
        phy=$(<"$out/$tree.dtb.phy")
        sed -e "s|$out/$tree.dtb|board.dtb|g" \
            -e "/csis@1c040000 .*phys:/s/\\[$phy, /[csis_dcphy, /g" \
            "$out/$tree.report" >"$out/$tree.norm"
    done
    diff -u "$out/base.norm" "$out/front.norm"
    if grep -E 'camera@|csis@1c0a0000' "$out/front.norm"; then exit 1; fi
    dt-validate -s "$out/schema" -l 'sony,imx386' "$out/missing-sw1.dtb" \
        >"$out/negative" 2>&1 || true
    grep -q "'sw1-supply' is a required property" "$out/negative" || { cat "$out/negative"; exit 1; }
    echo "No new schema diagnostics. Existing CSIS0 lines: $(grep -c 'csis@1c040000' "$out/base.norm")"
else
    echo "Optional binding validation skipped (install dtschema)" >&2
fi
