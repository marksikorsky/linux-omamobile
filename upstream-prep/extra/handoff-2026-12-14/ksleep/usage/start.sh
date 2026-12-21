#!/bin/bash
set -euo pipefail
cd /var/lib/k1214/usage
unit=komodo-usage-$(date +%H%M%S)
echo "$unit"
systemd-run --unit="$unit" --service-type=exec --property=RuntimeMaxSec=130 --property=TimeoutStopSec=12 \
    --property='ExecStopPost=/usr/bin/python3 -IB /var/lib/k1214/usage/run.py --restore' \
    --working-directory=/var/lib/k1214/usage /usr/bin/python3 -IBu /var/lib/k1214/usage/run.py "$@"
