#!/bin/bash
# Run once on a modem-free test boot, after check-display.sh.
# Media domains must remain powered between suspend cycles.
set -euo pipefail
cd /var/lib/k1214
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
D=/sys/kernel/debug/zuma_sleep
P=/sys/module/zuma_sleep/parameters
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fx 'slot b successful: yes'
[[ ! -e /run/zuma-prep-started ]]
[[ -f sleep-bringup && ! -d /sys/module/cpif && ! -e $D ]]
[[ $(systemctl is-active omamobile-komodo-modem-boot) == inactive ]]
! systemctl is-active --quiet omamobile-komodo-modem-nosleep || exit 1
[[ $(cat /sys/class/drm/card*-*/dpms) == Off && -e /dev/acd-debug ]]
grep -qx 'trigger_masked 1' "$S"
[[ $(cat /sys/class/power_supply/max77779-battery/status) == Discharging ]]
[[ $(cat /sys/class/power_supply/max77779-battery/capacity) -gt 25 ]]
[[ -e /sys/bus/spi/drivers/cs35l41/spi2.0 && -e /sys/bus/spi/drivers/cs35l41/spi2.1 ]]
modprobe drm_display_helper
touch /run/zuma-prep-started
insmod ./komodo_amps.ko
insmod ./zuma_sleep-vt.ko keep_display=1 pd_cycle=0x7ffcf s2mpu_nr=13 sleep_hint=6 wakeup_int_en=0x180bf
[[ ! -e "$D/pd_off" && $(<"$P/pd_cycle") == $((0x7ffcf)) ]]
tail -1 "$D/lpm_apply" >>steps.log
grep -q '^ispfe ON ' "$D/blocks"
cat "$P"/{pd_cycle,sleep_hint,s2mpu_nr,wakeup_int_en}
grep -E 'memory in sleep:|memory user aoc:' "$D/fwstats"
