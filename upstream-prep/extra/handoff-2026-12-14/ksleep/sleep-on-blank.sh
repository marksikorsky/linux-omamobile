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
[[ $secs =~ ^[1-9][0-9]?$ && $secs -ge 15 && $secs -le 90 ]] || exit 64
cd /var/lib/k1214
exec 8>/run/komodo-blank.lock
flock -n 8 || exit 75
# Hold the shared lab lock across the screen change, both module loads,
# the child test and cleanup. The child inherits this open file description.
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
mode=/sys/module/gs_decon/parameters/screen_off
battery=/sys/class/power_supply/max77779-battery
key_count=/sys/bus/platform/devices/gpio-keys/power/wakeup_active_count
check_ready() {
    [[ -x ./deep-test.sh && -x ./wifi.sh && -x ./aocsh.py ]]
    komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fx 'slot b successful: yes'
    if [[ $profile == offline ]]; then
        [[ -f sleep-bringup && ! -d /sys/module/cpif ]]
        [[ $(systemctl is-active omamobile-komodo-modem-boot) == inactive ]]
        ! systemctl is-active --quiet omamobile-komodo-modem-nosleep || exit 1
    else
        [[ -x ./phone_idle.py ]]
        [[ ! -f sleep-bringup && ! -e /run/zuma-prep-started && -d /sys/module/cpif ]]
        [[ $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]]
    fi
    [[ $(cat /sys/bus/platform/devices/gpio-keys/power/wakeup) == enabled ]]
    [[ $(<"$battery/status") == Discharging && $(<"$battery/capacity") -gt 25 ]]
    [[ ! -d /sys/module/zuma_sleep && ! -d /sys/module/komodo_amps && ! -d /sys/module/km4_check ]]
    grep -q '\[s2idle\]' /sys/power/mem_sleep
    grep -q '\[none\]' /sys/power/pm_test
    [[ -r /sys/class/rtc/rtc0/wakealarm && -z $(</sys/class/rtc/rtc0/wakealarm) ]]
}
check_ready
source ./touch-guard.sh
touch_init || { echo "Cannot monitor touchscreen activity." >&2; exit 1; }
original=$(<"$mode")
[[ $original == 0 || $original == 1 ]]
amps=0 driver=0 stopped=0 child=
cleanup() {
    local rc=$?
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    if [[ -n $child ]]; then
        kill -TERM "$child" 2>/dev/null
        wait "$child" 2>/dev/null
    fi
    if (( driver )); then rmmod zuma_sleep || rc=1; fi
    if (( amps )); then rmmod komodo_amps || rc=1; fi
    if [[ $(<"$mode") == 1 ]]; then echo "$original" >"$mode" || rc=1; fi
    if (( stopped )); then rc=130; fi
    exit "$rc"
}
trap cleanup EXIT
# Defer cancellation until a successful insmod is recorded for cleanup.
request_stop() {
    stopped=1
    if [[ -n $child ]]; then kill -TERM "$child" 2>/dev/null || :; fi
}
trap request_stop INT TERM HUP
check_cancel() { (( !stopped )) || exit 130; }
same_blank() {
    [[ $(<"$mode") == 1 && $(cat /sys/class/drm/card*-*/dpms) == Off &&
       $(<"$key_count") == "$keys" ]] &&
        awk -v frame="$frame" '
            $1=="frame_done" && $2==frame {same=1}
            $1=="trigger_masked" && $2==1 {masked=1}
            END {exit !(same && masked)}
        ' "$S" && touch_quiet
}
run_once() {
    local rc=0 phone= current
    frame=$(awk '$1=="frame_done"{print $2}' "$S")
    keys=$(<"$key_count")
    [[ $frame =~ ^[0-9]+$ && $keys =~ ^[0-9]+$ ]]
    same_blank || exit 0
    if [[ $profile == light ]]; then
        phone=$(./phone_idle.py) || exit 1
        [[ $phone =~ ^[0-9a-f]{64}$ ]] || exit 1
    fi
    # An intervening unblank can finish between polls. Frames reveal that edge.
    for (( j=0; j<8; j++ )); do
        sleep .25
        check_cancel
        same_blank || exit 0
    done
    check_ready
    if [[ $profile == light ]]; then
        current=$(./phone_idle.py) || exit 1
        [[ $current == "$phone" ]] || exit 1
    fi
    check_cancel
    same_blank || exit 0
    insmod ./komodo_amps.ko
    amps=1
    check_cancel
    same_blank || exit 0
    if [[ $profile == offline ]]; then
        [[ -f sleep-bringup && ! -d /sys/module/cpif ]]
        insmod ./zuma_sleep-vt.ko keep_display=1 pd_cycle=0x7ffcf s2mpu_nr=13 sleep_hint=6 wakeup_int_en=0x180bf
    else
        insmod ./zuma_sleep-vt.ko enable=0 keep_display=1 pd_cycle=0
    fi
    driver=1
    check_cancel
    same_blank || exit 0
    if [[ $profile == offline ]]; then
        tail -1 /sys/kernel/debug/zuma_sleep/lpm_apply >>steps.log
    fi
    check_cancel
    KOMODO_BLANK_FRAME=$frame KOMODO_BLANK_KEYS=$keys KOMODO_BLANK_TOUCH=$touch_start \
        KOMODO_BLANK_PHONE=$phone \
        ./deep-test.sh "$secs" "blank-$(date +%H%M%S)" keep "$profile" down &
    child=$!
    check_cancel
    wait "$child" || rc=$?
    check_cancel
    child=
    exit "$rc"
}
echo 1 >"$mode"
seen=0
for (( i=0; i<480; i++ )); do
    check_cancel
    # Sample BEFORE observing DPMS. Preserve the last lit sample even
    # while waiting for the controller to stop producing frames.
    touch_sample || exit 1
    case $(cat /sys/class/drm/card*-*/dpms) in
        On) seen=1; touch_start=$touch_stamp ;;
        Off)
            if (( seen )) && grep -qx 'trigger_masked 1' "$S"; then run_once; fi
            ;;
        *) exit 1 ;;
    esac
    sleep .25
done
echo "No new blanking event in two minutes, disarmed." >&2
exit 75
