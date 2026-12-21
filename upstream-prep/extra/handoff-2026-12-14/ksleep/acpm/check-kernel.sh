#!/bin/bash
# Compile only, against disposable copies. Does not install, load or flash.
set -euo pipefail
cd "$(dirname "$0")"
docker run --rm -i --pull=never --network=none -v komodo-work:/work:ro -v "$PWD:/diag:ro" \
  komodo-build:latest bash -euo pipefail <<'BUILD'
export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
src=/work/src/linux-komodo
build=/work/build/kernel-omarchy
d=$(mktemp -d)
cd "$d"
cp "$src"/drivers/firmware/samsung/exynos-acpm{.c,*.h} .
echo "48a824659c7cbdf14e8850f7a12848631a3eea894f2b5c8e29d1c069d5b62d03  exynos-acpm.c" | sha256sum -c -
cp exynos-acpm.c original.c
git apply --check -p4 /diag/queue-diag.patch
git apply -p4 /diag/queue-diag.patch
# Check MMIO and mailbox actions against the unmodified source.
for f in original exynos-acpm; do
    grep -E '(readl|readl_poll_timeout|writel|__io(read|write)32_copy|mbox_(send_message|client_txdone))\(' "$f.c" >"$f.io"
done
cmp original.io exynos-acpm.io
sed -n '/^enum acpm_phase {/,/^static void acpm_stop_trace/p' exynos-acpm.c | sed '$d' >diag.h
sed -n '/^static void acpm_stop_trace/,/^static void acpm_sample_end/p' exynos-acpm.c | sed '$d' >>diag.h
sed -n '/^static void acpm_sample_end/,/^}/p' exynos-acpm.c >>diag.h
sed -n '/^static int acpm_wait_for_queue_slots/,/^}/p; /^int acpm_do_xfer/,/^}/p' exynos-acpm.c >xfer.h
gcc -I. -Wall -Werror -O2 /diag/test-queue.c -o test-queue
./test-queue
printf "obj-y := acpm-protocol.o\nacpm-protocol-y := exynos-acpm.o\n" >Makefile
make -s -C "$build" ARCH=arm64 LLVM=1 W=1 M="$d" exynos-acpm.o
grep -o "KBUILD_MODNAME=[^ ]*" .exynos-acpm.o.cmd |head -1
"$src/scripts/checkpatch.pl" --terse --no-tree --no-signoff /diag/queue-diag.patch
llvm-nm exynos-acpm.o >symbols
grep "acpm_pm_event" symbols
grep " U __tracepoint_suspend_resume" symbols
echo "ACPM diagnostic object built successfully"
BUILD
