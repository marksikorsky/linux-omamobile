#!/bin/bash
# Host checks only. Never load the modules or access the phone.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# == 0 || ( $# == 1 && $1 == --modules ) ]] || exit 64
tmp=$(mktemp -d)
cleanup() {
    local file
    for file in "$tmp/linux/clk.h" "$tmp/cp2" "$tmp"/*.txt; do
        if [[ -f $file ]]; then unlink "$file"; fi
    done
    rmdir "$tmp/linux" "$tmp"
}
trap cleanup EXIT
mkdir "$tmp/linux"
touch "$tmp/linux/clk.h"
"${CC:-cc}" -std=gnu11 -Wall -Wextra -Werror -Wno-missing-field-initializers \
    -DKOMODO_CP_TRIAL -I"$tmp" tests/cp2-mmio.c -o "$tmp/cp2"
"$tmp/cp2"
"${CC:-cc}" -std=gnu11 -Wall -Wextra -Werror -Wno-missing-field-initializers \
    -DKOMODO_CP_TRIAL -DKOMODO_CP_RTC_TRIAL -I"$tmp" tests/cp2-mmio.c -o "$tmp/cp2"
"$tmp/cp2"

# Optional comparison after ./build.sh cp2, ./build.sh cp2-rtc and ./build.sh.
[[ $# == 1 ]] || exit 0
export PATH="${LLVM_BIN:-/opt/homebrew/opt/llvm/bin}:$PATH"
for name in zuma_sleep zuma_sleep-cp2 zuma_sleep-cp2-rtc; do
    file=".build/$name.ko"
    [[ -s $file && $file -nt zuma_sleep_cp.h && $file -nt zuma_sleep.c ]]
    llvm-readelf -h -p .modinfo -p .rodata "$file" >"$tmp/$name.txt"
    llvm-nm "$file" >>"$tmp/$name.txt"
    grep -q 'Machine:.*AArch64' "$tmp/$name.txt"
    grep -q ' name=zuma_sleep$' "$tmp/$name.txt"
    grep -q 'refusing deep sleep with CPIF bound' "$tmp/$name.txt"
    grep ' vermagic=' "$tmp/$name.txt" | sed 's/^.* vermagic=//' >"$tmp/$name-abi.txt"
done
cmp "$tmp/zuma_sleep-abi.txt" "$tmp/zuma_sleep-cp2-abi.txt"
cmp "$tmp/zuma_sleep-abi.txt" "$tmp/zuma_sleep-cp2-rtc-abi.txt"
if grep -q rtc_owner "$tmp/zuma_sleep.txt" "$tmp/zuma_sleep-cp2.txt"; then exit 1; fi
grep -q ' parmtype=rtc_owner:uint$' "$tmp/zuma_sleep-cp2-rtc.txt"
grep -q ' U pm_system_wakeup$' "$tmp/zuma_sleep-cp2-rtc.txt"
if grep -Eq 'cp_trial|km_cp_|km_gpio|km_trace|km_outputs|CP preflight|pm_system_wakeup|cp2-core:' "$tmp/zuma_sleep.txt"; then
    echo 'Trial code in normal module' >&2
    exit 1
fi
grep -q ' parmtype=cp_trial:bool$' "$tmp/zuma_sleep-cp2.txt"
grep -q ' b cp_trial$' "$tmp/zuma_sleep-cp2.txt"
grep -q 'CP preflight refused' "$tmp/zuma_sleep-cp2.txt"
grep -q ' U pm_system_wakeup$' "$tmp/zuma_sleep-cp2.txt"
grep -q 'cp2-core: guard' "$tmp/zuma_sleep-cp2.txt"
echo "Separate CP trial and normal modules for $(cat "$tmp/zuma_sleep-abi.txt")"

# Compare all executable instructions and relocations if the pre-cp2 build is present.
if [[ -s .build/before-cp2/zuma_sleep.ko ]]; then
    llvm-objdump -dr .build/before-cp2/zuma_sleep.ko | sed '/file format/d' >"$tmp/pre.txt"
    llvm-objdump -dr .build/zuma_sleep.ko | sed '/file format/d' >"$tmp/post.txt"
    cmp "$tmp/pre.txt" "$tmp/post.txt"
    echo 'Normal module disassembly matches pre-cp2'
fi
