#!/bin/bash
set -eu
cd "$(dirname "$0")"
mkdir -p .build
docker run --rm --pull=never -v komodo-work:/work:ro -v "$PWD":/sp komodo-build:latest bash -ec '
    export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
    D=/tmp/ksleep
    mkdir "$D"
    cp /sp/komodo_meter.c /sp/komodo_rails.c /sp/komodo_amps.c /sp/km4_resume.h /sp/km4_check.c /sp/zuma_sleep.c /sp/zuma_sleep_{tables,gates,pd,display}.h /sp/Makefile "$D/"
    make -j3 -s -C /work/build/kernel-omarchy ARCH=arm64 LLVM=1 W=1 M="$D" modules
    cp "$D/zuma_sleep.ko" "$D/km4_check.ko" "$D/komodo_amps.ko" "$D/komodo_rails.ko" "$D/komodo_meter.ko" /sp/.build/
'
shasum -a 256 .build/{zuma_sleep,km4_check,komodo_amps,komodo_rails,komodo_meter}.ko
