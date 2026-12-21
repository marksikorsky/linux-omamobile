#!/bin/bash
# Check whether the kernel exports everything required for a boot-local trial.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/panel
docker run --rm -i --pull=never -v komodo-work:/work:ro -v "$PWD":/src:ro \
  -v "$(cd ../.build/panel && pwd)":/out komodo-build:latest bash -se <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
b=/work/build/kernel-omarchy
s=/work/src/linux-komodo
p=drivers/gpu/drm/google
mkdir -p /tmp/test/$p
cd /tmp/test
cp "$s/$p"/{gs-decon.c,gs-dsim.h} "$p/"
echo "718dba4be2ad8ba1b0f91cc456e5acfee9666e3ab9118a022a5081ca6e2119e0  $p/gs-decon.c"|sha256sum -c -
git apply /src/gs-decon-idle.patch
cd "$p"
sed '/^static struct platform_driver gs_decon_platform_driver =/,$s/\.name = "gs-decon",/.name = "gs-decon-lab",/' gs-decon.c > komodo_scan.c
grep 'name = "gs-decon-lab"' komodo_scan.c
sed -i '/^module_platform_driver(gs_decon_platform_driver);/d; /^MODULE_DEVICE_TABLE(of, gs_decon_of_match);/d' komodo_scan.c
cat /src/panel-lab.inc >> komodo_scan.c
echo 'obj-m := komodo_scan.o' > Makefile
make -s -C "$b" M="$PWD" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror modules
cp komodo_scan.{c,ko} /out/
sha256sum /out/komodo_scan.ko
BUILD
