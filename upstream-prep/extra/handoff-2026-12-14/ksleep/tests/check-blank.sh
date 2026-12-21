#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker run --pull=never --rm --network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges \
    --user=65534:65534 --tmpfs=/tmp:rw,exec,nosuid,nodev,size=48m -v "$PWD:/lab:ro" \
    --entrypoint=/usr/bin/python3 omamobile-host:latest -B /lab/tests/test_blank.py "$@"
