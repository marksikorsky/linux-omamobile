#!/bin/bash
# Run once on a test boot, after check-display.sh. CP mode follows cp-core.sh.
# These 14 idle domains stay off until reboot. Do not start the camera.
set -euo pipefail
cd /var/lib/k1214
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
D=/sys/kernel/debug/zuma_sleep
P=/sys/module/zuma_sleep/parameters
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fx 'slot b successful: yes'
[[ ! -e /run/zuma-prep-started ]]
profile=${1:-offline}
if [[ $profile == cp ]]; then
    [[ ! -f sleep-bringup && -f /run/zuma-cp-core-ok && $(<"$P/keep_cp") == Y ]]
    [[ $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]]
    grep -q '^cycle: down 0x7 stuck 0x0 up 0x7 refused 0x0 waits 0 .*plane restored 1$' "$D/status"
    [[ $(grep -c ' off ' "$D/blocks") == 0 ]]
else
    [[ $profile == offline && -f sleep-bringup && ! -d /sys/module/cpif && ! -e $D ]]
    [[ $(systemctl is-active omamobile-komodo-modem-boot) == inactive ]]
    ! systemctl is-active --quiet omamobile-komodo-modem-nosleep || exit 1
fi
[[ $(cat /sys/class/drm/card*-*/dpms) == Off && -e /dev/acd-debug ]]
grep -qx 'trigger_masked 1' "$S"
[[ $(cat /sys/class/power_supply/max77779-battery/status) == Discharging ]]
[[ $(cat /sys/class/power_supply/max77779-battery/capacity) -gt 25 ]]
[[ -e /sys/bus/spi/drivers/cs35l41/spi2.0 && -e /sys/bus/spi/drivers/cs35l41/spi2.1 ]]
modprobe drm_display_helper
touch /run/zuma-prep-started
if [[ $profile == offline ]]; then
    insmod ./komodo_amps.ko
    insmod ./zuma_sleep-vt.ko keep_display=1 pd_cycle=7 s2mpu_nr=7 sleep_hint=6 wakeup_int_en=0x180bf
fi
tail -1 "$D/lpm_apply" >>steps.log
for b in mfc tpu aur g2d gdc gse mcsc rgbp tnr yuvp bw eh dpuf1 ispfe; do
    printf '%(%T)T pd_off %s\n' -1 "$b" >>steps.log
    sync -f steps.log
    echo "$b" >"$D/pd_off"
    grep -q "^$b off " "$D/blocks"
    sleep 0.5
done
if [[ $profile == offline ]]; then rfkill block bluetooth; fi
cat "$P"/{pd_cycle,sleep_hint,s2mpu_nr,wakeup_int_en}
grep -E 'memory in sleep:|memory user aoc:' "$D/fwstats"
