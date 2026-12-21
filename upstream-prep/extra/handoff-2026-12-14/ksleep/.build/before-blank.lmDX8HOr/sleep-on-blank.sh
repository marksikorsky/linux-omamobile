#!/bin/bash
# One supervised DPMS cycle. Autoload only for this test, never on boot.
# Run under a transient systemd unit. Never changes CP state.
set -euo pipefail
secs=${1:-30}
profile=${KOMODO_BLANK_PROFILE-light}
[[ $profile == offline || $profile == light ]] || exit 64
if (( $# > 2 )) || [[ ${2-down} != down ]]; then
    echo "Only 'down' is supported. Connected standby hit an ACPM timeout and watchdog reset." >&2
    exit 64
fi
[[ $secs =~ ^[1-9][0-9]*$ && $secs -ge 15 && $secs -le 90 ]]
cd /var/lib/k1214
exec 8>/run/komodo-blank.lock
flock -n 8 || exit 75
komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fx 'slot b successful: yes'
if [[ $profile == offline ]]; then
    [[ -f sleep-bringup && ! -d /sys/module/cpif ]]
    [[ $(systemctl is-active omamobile-komodo-modem-boot) == inactive ]]
    ! systemctl is-active --quiet omamobile-komodo-modem-nosleep || exit 1
else
    [[ ! -f sleep-bringup && ! -f /run/zuma-prep-started ]]
    [[ $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]]
fi
[[ $(cat /sys/bus/platform/devices/gpio-keys/power/wakeup) == enabled ]]
[[ $(cat /sys/class/power_supply/max77779-battery/status) == Discharging ]]
[[ ! -d /sys/module/zuma_sleep && ! -d /sys/module/komodo_amps && ! -d /sys/module/km4_check ]]
grep -q '\[s2idle\]' /sys/power/mem_sleep
grep -q '\[none\]' /sys/power/pm_test
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
mode=/sys/module/gs_decon/parameters/screen_off
original=$(<"$mode")
[[ $original == 0 || $original == 1 ]]
amps=0 driver=0
cleanup() {
    local rc=$?
    trap - EXIT
    set +e
    if (( driver )); then rmmod zuma_sleep || rc=1; fi
    if (( amps )); then rmmod komodo_amps || rc=1; fi
    if [[ $(<"$mode") == 1 ]]; then echo "$original" >"$mode" || rc=1; fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo 1 >"$mode"
# A new on-to-off edge is mandatory. Never loop back into sleep after wake.
seen=0
for (( i=0; i<480; i++ )); do
    case $(cat /sys/class/drm/card*-*/dpms) in
        On) seen=1 ;;
        Off)
            if (( seen )) && grep -qx 'trigger_masked 1' "$S"; then
                sleep 2
                [[ $(cat /sys/class/drm/card*-*/dpms) == Off ]] || exit 0
                modprobe drm_display_helper
                insmod ./komodo_amps.ko
                amps=1
                if [[ $profile == offline ]]; then
                    [[ -f sleep-bringup && ! -d /sys/module/cpif ]]
                    insmod ./zuma_sleep-vt.ko keep_display=1 pd_cycle=0x7ffcf s2mpu_nr=13 sleep_hint=6 wakeup_int_en=0x180bf
                    driver=1
                    tail -1 /sys/kernel/debug/zuma_sleep/lpm_apply >>steps.log
                else
                    insmod ./zuma_sleep-vt.ko enable=0 keep_display=1 pd_cycle=0
                    driver=1
                fi
                ./deep-test.sh "$secs" "blank-$(date +%H%M%S)" keep "$profile" down
                exit
            fi
            ;;
        *) exit 1 ;;
    esac
    sleep .25
done
echo "No new blanking event in two minutes, disarmed." >&2
exit 75
