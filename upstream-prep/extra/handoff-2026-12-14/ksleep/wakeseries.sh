#!/bin/bash
# try wake-enable masks until a 20 s sleep holds
for m in 0x180bf 0x80bf 0x1f03f; do
  echo $((m)) > /sys/module/zuma_sleep/parameters/wakeup_int_en
  echo "$(date +%T) SERIES mask $m" >> /var/lib/k1214/sleep.log
  t0=$(date +%s)
  DEADMAN=120 TAIL=3 /var/lib/k1214/st.sh real 20
  dt=$(( $(date +%s) - t0 ))
  echo "$(date +%T) SERIES mask $m took ${dt}s" >> /var/lib/k1214/sleep.log
  [ $dt -ge 25 ] && break
  sleep 3
done
echo "$(date +%T) SERIES done" >> /var/lib/k1214/sleep.log
