#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/idle
docker run --pull=never --rm -i -v komodo-work:/work:ro -v "$PWD":/src:ro \
  -v "$(cd ../.build/idle && pwd)":/out komodo-build:latest bash -se <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
b=/work/build/kernel-omarchy
s=/work/src/linux-komodo
p=drivers/gpu/drm/google
mkdir -p /tmp/test/$p
cd /tmp/test
cp "$s/$p"/{gs-decon.c,gs-dsim.h} "$p/"
echo "718dba4be2ad8ba1b0f91cc456e5acfee9666e3ab9118a022a5081ca6e2119e0  $p/gs-decon.c"|sha256sum -c -
git apply --check /src/gs-decon-idle.patch
git apply /src/gs-decon-idle.patch
echo 'obj-m := gs-decon.o' > "$p/Makefile"
make -s -C "$b" M="$PWD/$p" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror gs-decon.o
cp "$p"/gs-decon.{c,o} /out/
llvm-nm "$p/gs-decon.o" |grep -E 'gs_decon_(enable_vblank|master_drop)|idle_scanout_store'
cd "$s"
scripts/checkpatch.pl --no-tree --no-signoff --terse /src/gs-decon-idle.patch
BUILD
