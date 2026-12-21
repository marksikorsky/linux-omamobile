#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/c2
python3 -B c2-overlay.py > ../.build/c2/c2.dtso
docker run --pull=never --rm -i -v komodo-work:/work:ro -v "$PWD":/src:ro \
  -v "$(cd ../.build/c2 && pwd)":/out komodo-build:latest bash -se <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
b=/work/build/kernel-omarchy
mkdir /tmp/c2
cd /tmp/c2
"$b/scripts/dtc/dtc" -I dts -O dtb -o c2.dtbo /out/c2.dtso
"$b/scripts/dtc/dtc" -I dtb -O dts -o /out/check.dts c2.dtbo
test "$(grep -c 'cpu-idle-states =' /out/check.dts)" = 16
! grep -q '__fixups__' /out/check.dts
python3 - <<'PY' > overlay.h
print('static const unsigned char komodo_dtbo[] __aligned(8) = {' +
      ','.join(map(str,open('c2.dtbo','rb').read())) + '};')
PY
cp /src/komodo_c2.c .
echo 'obj-m := komodo_c2.o' > Makefile
make -s -C "$b" M="$PWD" ARCH=arm64 LLVM=1 W=1 KCFLAGS=-Werror modules
llvm-nm -u komodo_c2.ko | grep -E 'of_overlay|qos|notifier'
cp komodo_c2.ko /out/
sha256sum /out/komodo_c2.ko
BUILD
