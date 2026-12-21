#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/idle
docker run --pull=never --rm -i -v komodo-work:/work:ro -v "$PWD":/src:ro \
 -v "$(cd ../.build/idle && pwd)":/out komodo-build:latest bash -se <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
b=/work/build/kernel-omarchy
mkdir /tmp/mif
cd /tmp/mif
cp /src/komodo_mif.c .
echo 'obj-m := komodo_mif.o' > Makefile
make -s -C "$b" M="$PWD" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror modules
llvm-nm -u komodo_mif.ko | grep -E 'rpm_resume|clk_set_rate|clk_get_rate'
cp komodo_mif.ko /out/
sha256sum /out/komodo_mif.ko
BUILD
