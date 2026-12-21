#!/bin/bash
# SPDX-License-Identifier: MIT
# Offline gesture replay. Git objects verified against the Dec 14 image.
set -euo pipefail
cd "$(dirname "$0")"
repo=$(cd ../../../omamobile && pwd)
pkg="$repo/packages/omamobile-shell"
lab=$(mktemp -d)
trap 'rm -rf -- "$lab"' EXIT
mkdir "$lab/bin"
cp "$pkg/bin/omamobile-keys" "$pkg/bin/omamobile-doubletap" "$lab/bin/"
cp test_tap.py "$lab/"
git -C "$repo" cat-file blob c230320209da73ab4c9f5c599d7ce5f37b632dc4 >"$lab/old-keys"
chmod -R a+rX "$lab"
docker run --rm --pull=never --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --user=65534:65534 --pids-limit=32 \
    --tmpfs=/tmp:rw,exec,nosuid,nodev,size=32m -v "$lab:/lab:ro" -w /lab \
    omamobile-host:latest bash -ec '
sha256sum -c - <<EOF
09fb0a1835d0d85c0ffd773008db22f6f2d672ed1ae26b5846d8b92b1af5ad92  old-keys
257284354b675d9255c43038b6411faf664c42b54f55307d1a2bf6e8deb73e11  bin/omamobile-doubletap
EOF
python3 -B test_tap.py
OMAMOBILE_POWER_KEY_ANDROID=1 python3 -B test_tap.py'
