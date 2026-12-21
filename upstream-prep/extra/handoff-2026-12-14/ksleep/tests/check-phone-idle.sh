#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Source-only fixtures. No modem, SIM, host service, or radio access.
set -euo pipefail
cd "$(dirname "$0")"
repo=$(cd ../../../omamobile && pwd)
base="$HOME/komodo-work/build/sit-ims.qsjilGsb"
pkg=packages/omamobile-modem-sit
lab=$(mktemp -d)
trap 'rm -rf -- "$lab"' EXIT
for tree in esim current; do
    src=$repo
    if [[ $tree == esim ]]; then src="$base/profiles/compat"; fi
    mkdir -p "$lab/$tree"/{test,lib}
    cp "$src/$pkg"/lib/*.py "$lab/$tree/lib/"
    cp "$repo/$pkg/test/env.py" test_phone_idle.py ../phone_idle.py "$lab/$tree/test/"
done
cp "$base/phone_bringup.py" "$lab/esim/lib/bringup.py"
chmod -R a+rX "$lab"
docker run --rm --pull=never --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --user=65534:65534 --pids-limit=48 --ulimit core=0 \
    --tmpfs=/tmp:rw,exec,nosuid,nodev,size=48m -v "$lab:/input:ro" -w /input \
    omamobile-host:latest bash -ec '
sha256sum -c - <<EOF
4610b2d71a589578e66dbd37157753ab05d7f275e628d4f6ca37eede98e3bf32  esim/lib/service.py
a25d7765d6581817c4c676e8b690e4656020e0df61be76defe4e51c5e1081998  esim/lib/bringup.py
3513a01751c16750a22b515ddfaf8d312eb1c9c05a7b4233b3401b1fecc24433  esim/lib/paths.py
EOF
for tree in esim current; do
    echo "$tree"
    timeout 35 python3 -B "$tree/test/test_phone_idle.py" -v
done'
