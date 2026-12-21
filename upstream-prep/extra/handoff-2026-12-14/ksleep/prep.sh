#!/bin/bash
# prep.sh BLOCKS...: sleep preparation, one step at a time, each step written to disk before it runs
L=/var/lib/k1214/steps.log; D=/sys/kernel/debug/zuma_sleep
step() { echo "$(date +%T) up $(cut -d. -f1 /proc/uptime): $*" >> $L; sync -f $L; }
step "== prep start"
[ -d $D ] || { step insmod; insmod /var/lib/k1214/zuma_sleep.ko; }
step lpm_apply; r=$(tail -1 $D/lpm_apply); step "lpm_apply done: $r"
echo 10 > /sys/module/zuma_sleep/parameters/s2mpu_nr
echo $((0x180bf)) > /sys/module/zuma_sleep/parameters/wakeup_int_en
for b in "$@"; do step "pd_off $b"; echo $b > $D/pd_off; step "pd_off $b rc=$?"; sleep 0.5; done
step "prep done; on: $(grep ON $D/blocks | awk "{printf \"%s \", \$1}")"
