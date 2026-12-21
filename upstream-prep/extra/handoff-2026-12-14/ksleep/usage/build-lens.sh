#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/lens
docker run --rm --pull=never -i -v komodo-work:/work:ro -v "$PWD":/src:ro \
  -v "$(cd ../.build/lens && pwd)":/out komodo-build:latest bash -se <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
s=/work/src/linux-komodo
b=/work/build/kernel-omarchy
# Debug information embeds the path. Recreate the original build directory
# in this single-use container so we can verify the exact installed module.
d=/tmp/tmp.Y2TrHIU8UG
mkdir -m700 "$d"
cd "$d"
p=drivers/media/i2c
mkdir -p "$p"
cp "$s/$p/ak7375.c" "$p"
echo "63b813a8533696ffee8a9e8db386d411515faa1b47cc0c020a55d170e6a03e41  $p/ak7375.c"|sha256sum -c -
echo "74e2eb3e718bc0719d2d619398fcd71c4465f6241e6b19eee0602459c7073a57  $b/$p/ak7375.ko"|sha256sum -c -
git apply --check /src/ak7375-idle.patch
git apply /src/ak7375-idle.patch
echo 'obj-m := ak7375.o' > "$p/Makefile"
make -s -j3 -C "$b" M="$d/$p" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror modules
for symbol in pm_runtime_force_suspend pm_runtime_force_resume; do
    llvm-nm -u "$p/ak7375.ko" |grep -w "$symbol"
done
echo "fa0b40d1155fa93f370c7fc008303308be160c3fe103f8c3582fbf3e14392ae4  $p/ak7375.ko"|sha256sum -c -
cp "$p/ak7375.ko" /out/
sha256sum /out/*.ko
BUILD
