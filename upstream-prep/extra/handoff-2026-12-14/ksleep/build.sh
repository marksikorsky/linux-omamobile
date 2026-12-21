#!/bin/bash
set -eu
cd "$(dirname "$0")"
mkdir -p .build
case ${1-default} in
    default|cp2|cp2-rtc|km4-ffc) ;;
    *) exit 64 ;;
esac
docker run --rm -e PROFILE="${1-default}" --pull=never -v komodo-work:/work:ro -v "$PWD":/sp komodo-build:latest bash -ec '
    export PATH=/work/downloads/clang-r596125/tree/bin:$PATH
    D=/tmp/ksleep
    mkdir "$D"
    cp /sp/komodo_meter.c /sp/komodo_rails.c /sp/komodo_amps.c /sp/km4_resume.h /sp/km4_check.c /sp/zuma_sleep.c /sp/zuma_sleep_{tables,gates,pd,display,cp}.h /sp/Makefile "$D/"
    if [[ $PROFILE == km4-ffc ]]; then
        make -j3 -s -C /work/build/kernel-omarchy ARCH=arm64 LLVM=1 W=1 M="$D" KCFLAGS=-DKOMODO_KM4_FFC km4_check.ko
        cp "$D/km4_check.ko" /sp/.build/km4_check-ffc.ko
        exit 0
    fi
    if [[ $PROFILE == cp2 || $PROFILE == cp2-rtc ]]; then
        flags=-DKOMODO_CP_TRIAL
        if [[ $PROFILE == cp2-rtc ]]; then flags+=" -DKOMODO_CP_RTC_TRIAL"; fi
        make -j3 -s -C /work/build/kernel-omarchy ARCH=arm64 LLVM=1 W=1 M="$D" KCFLAGS="$flags" zuma_sleep.ko
        cp "$D/zuma_sleep.ko" "/sp/.build/zuma_sleep-$PROFILE.ko"
        exit 0
    fi
    make -j3 -s -C /work/build/kernel-omarchy ARCH=arm64 LLVM=1 W=1 M="$D" modules
    cp "$D/zuma_sleep.ko" "$D/km4_check.ko" "$D/komodo_amps.ko" "$D/komodo_rails.ko" "$D/komodo_meter.ko" /sp/.build/
'
if [[ ${1-default} == km4-ffc ]]; then shasum -a 256 .build/km4_check-ffc.ko; exit; fi
if [[ ${1-default} != default ]]; then shasum -a 256 ".build/zuma_sleep-$1.ko"; exit; fi
shasum -a 256 .build/{zuma_sleep,km4_check,komodo_amps,komodo_rails,komodo_meter}.ko
