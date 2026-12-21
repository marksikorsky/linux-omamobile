#!/bin/bash
# No SSH, radio access, service control, device nodes or boot images.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
: "${FACTORY_ZIP:=$HOME/komodo-work/stock/komodo-cp4a.261105.040.a1-factory-ef15b7ca.zip}"
: "${DT_PY:=python3}"
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
"$DT_PY" -B ../camera-tele/read-stock.py "$FACTORY_ZIP" "$out"
"$DT_PY" -B check-vendor.py "$FACTORY_ZIP" "$out/vendor.img"
docker run --network none --pull never --rm -v komodo-work:/work:ro \
    -v "$PWD:/nfc:ro" -v "$out:/out" komodo-build:latest bash /nfc/build.sh
"$DT_PY" -B check-board.py "$out"
PATH="$(dirname "$DT_PY"):$PATH" bash check-schema.sh "$out"
"$DT_PY" -B check-driver.py "$out"
