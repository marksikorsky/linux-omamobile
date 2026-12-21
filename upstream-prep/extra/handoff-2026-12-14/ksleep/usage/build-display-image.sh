#!/bin/bash
# Build a local Image only. Never opens a block device or a connection to a phone.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../.build/display
docker run --pull=never --rm -i -v komodo-work:/base:ro -v "$PWD":/patch:ro \
  -v "$(cd ../.build/display && pwd)":/out komodo-build:latest bash -se <<'BUILD'
set -euo pipefail
mkdir -p /work/src /work/build
ln -s /base/downloads /work/downloads
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
s=/work/src/linux-komodo
b=/work/build/kernel-omarchy
orig=/base/build/kernel-omarchy
echo "449376d97c9b9d954cd19da4c4fe60c3292667a5bbf0acd2973a7659c03eeda3  $orig/.config" |sha256sum -c -
echo "633281bf11d850b9b76d3182b38c75d73b399b3be06d3ec442a4b01bad1e0978  $orig/arch/arm64/boot/Image" |sha256sum -c -
# The existing volume contains a later debug build. Recompile the restored UFS
# source first. Compare the uncompressed #8 Image apart from the GNU build ID.
mkdir -p "$s" "$b"
cd /base/src/linux-komodo
tar --exclude=.git -cf - . | tar xf - -C "$s"
cd "$orig"
tar --exclude='*.o' --exclude='*.ko' --exclude='./vmlinux' --exclude='./vmlinux.unstripped' \
    --exclude='./.tmp_vmlinux*' --exclude='./arch/arm64/boot/Image*' -cf - . | tar xf - -C "$b"
cd "$b"
# Keep the cached objects in a read-only volume. Output files live in this container.
python3 - "$orig" <<'PY'
from pathlib import Path
import os,sys
base=Path(sys.argv[1])
for src in base.rglob('*.o'):
    p=src.relative_to(base)
    if str(p) in ('vmlinux.o','init/version.o','init/version-timestamp.o','drivers/ufs/host/ufs-exynos.o'): continue
    if p.name.startswith('.tmp_vmlinux') or str(p).startswith(('arch/arm64/kernel/vdso','scripts/')): continue
    os.symlink(src,p)
PY
mkdir /tmp/cc
cat >/tmp/cc/clang <<'CC'
#!/bin/bash
set -e
prev=''
for arg in "$@"; do
    if [[ $prev == -o && $arg == *.o && -L $arg && $(readlink "$arg") == /base/build/kernel-omarchy/* ]]; then
        echo "$arg" >>/tmp/rebuilt
        if (( $(wc -l </tmp/rebuilt) > 150 )); then
            echo "Too many objects changed, inspect build flags" >&2
            exit 1
        fi
        unlink "$arg"
    fi
    prev=$arg
done
exec /work/downloads/clang-r596125/tree/bin/clang "$@"
CC
chmod 755 /tmp/cc/clang
export PATH=/tmp/cc:$PATH
build_image() {
  make -s -j6 ARCH=arm64 LLVM=1 LOCALVERSION=+ Image || { head -12 /tmp/rebuilt || :; return 1; }
}
export KBUILD_BUILD_USER=root KBUILD_BUILD_HOST=74118e120dfd
# Only the final timestamp object carried #8 in the original incremental
# build. Preserve the blank temporary version and the earlier cpio mtime.
echo 'include/generated/utsversion.h: KBUILD_BUILD_TIMESTAMP := Tue Dec 15 00:30:32 UTC 2026' >>"$s/init/Makefile"
echo 'usr/initramfs_data.cpio: KBUILD_BUILD_TIMESTAMP := Mon Dec 14 02:45:36 UTC 2026' >>"$s/usr/Makefile"
echo 7 >.version
build_image
python3 - <<'PY'
from pathlib import Path
import hashlib,struct
raw=Path('arch/arm64/boot/Image').read_bytes()
i=39647920
if len(raw)!=51329536 or raw[i-16:i]!=struct.pack('<III4s',4,20,3,b'GNU'):
    raise SystemExit('unexpected image size or GNU build ID note')
if hashlib.sha256(raw[:i]+bytes(20)+raw[i+20:]).hexdigest()!='b6027c8e1a0963e8581ad8203bdf507977d620ecfaf9aa04ffec1e5eaf9a4dfe':
    raise SystemExit('image differs from boot #8 beyond the GNU build ID')
print('Reference #8 matched except for build ID',raw[i:i+20].hex())
PY
cd "$s"
sed -i '$d' init/Makefile
cmp init/Makefile /base/src/linux-komodo/init/Makefile
git apply --check /patch/gs-decon-idle.patch
git apply /patch/gs-decon-idle.patch
cd "$b"
if [[ -L drivers/gpu/drm/google/gs-decon.o ]]; then unlink drivers/gpu/drm/google/gs-decon.o; fi
export KBUILD_BUILD_HOST=komodo-local
echo 10 >.version
build_image
test "$(cat include/config/kernel.release)" = '7.3.0-rc6-omamobile-komodo+'
grep -q '^#define UTS_VERSION "#11 ' include/generated/utsversion.h
llvm-nm vmlinux | grep -E ' [tT] idle_scanout_store$'
cp arch/arm64/boot/Image /out/Image-display-test
cp include/generated/utsversion.h /out/utsversion.h
cd /out
sha256sum Image-display-test |tee SHA256SUMS
BUILD
