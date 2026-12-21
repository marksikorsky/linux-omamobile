#!/bin/bash
# Dry run. No firmware sleep, no changes to the modem or idle domains.
set -euo pipefail
cd /var/lib/k1214
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
D=/sys/kernel/debug/zuma_sleep
P=/sys/module/zuma_sleep/parameters
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
T=/sys/module/suspend/parameters/pm_test_delay
C=/sys/kernel/debug/gs201-pcie-cp/status
komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fx 'slot b successful: yes'
[[ $(<"$P/keep_cp") == Y && $(<"$P/keep_display") == Y && $(<"$P/pd_cycle") == 7 ]]
[[ $(cat /sys/bus/platform/devices/*ufs*/spm_lvl) == 5 && $(<"$P/deadman_s") == 0 ]]
[[ $(cat /sys/class/drm/card*-*/dpms) == Off && $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]]
[[ -e /sys/module/komodo_amps && -z $(cat /sys/class/rtc/rtc0/wakealarm) ]]
! grep -qv '^closed$' /proc/asound/card0/pcm*/sub*/status || exit 1
grep -qx 'trigger_masked 1' "$S"
grep -q '\[none\]' /sys/power/pm_test
grep -q '\[s2idle\]' /sys/power/mem_sleep
grep -q '^state: cp -, phy 1/0, link 0, atu 0' "$C"
grep -q '^faults: 0x0, ctrl irq off' "$C"
n=$(awk '/^suspends /{print $2+0}' "$D/status")
delay=$(<"$T")
trap 'echo s2idle >/sys/power/mem_sleep; echo none >/sys/power/pm_test; echo "$delay" >"$T"' EXIT
echo 1 >"$T"
echo core >/sys/power/pm_test
echo deep >/sys/power/mem_sleep
grep -q '\[core\]' /sys/power/pm_test
echo mem >/sys/power/state
head -4 "$D/status"
[[ $(awk '/^suspends /{print $2+0}' "$D/status") == $((n+1)) ]]
grep -q '^cycle: down 0x7 stuck 0x0 up 0x7 refused 0x0 waits 0 .*plane restored 1$' "$D/status"
[[ $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]]
touch /run/zuma-cp-core-ok
