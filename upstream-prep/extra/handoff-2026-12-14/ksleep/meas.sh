#!/bin/bash
# meas.sh SECONDS LABEL: one sleep on battery, then the first averaged-current sample after the wake-up
secs=${1:-60}; label=${2:-test}
systemctl is-active -q x-cur-sampler || systemd-run -q --unit=x-cur-sampler /var/lib/k1214/cur.sh
sleep 2
echo "$(date +%T) MEAS $label: ${secs}s, status $(cat /sys/class/power_supply/max77779-battery/status)" >> /var/lib/k1214/sleep.log
DEADMAN=120 TAIL=3 /var/lib/k1214/st.sh real $secs
r=$(awk "NR>1 && \$1-p>15 {f=NR; g=\$1-p} {p=\$1; a[NR]=\$0} END {split(a[f],x,\" \"); split(a[f+1],y,\" \"); printf \"gap %.0fs first avg %d next %d\", g, x[3]/1000, y[3]/1000}" /run/cur.log)
echo "$(date +%T) MEAS $label result: $r; $(grep "last: SoC" /sys/kernel/debug/zuma_sleep/status)" >> /var/lib/k1214/sleep.log
echo "$(date +%T) MEAS $label done" >> /var/lib/k1214/sleep.log
