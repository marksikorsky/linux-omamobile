#!/bin/bash
# Komodo bring-up only. Run in a transient system service, independent of SSH.
# Requires an already blanked display with gs_decon.screen_off=1.
set -euo pipefail
cd /var/lib/k1214
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
secs=${1:-60}
label=${2:-keep}
[[ $secs =~ ^[1-9][0-9]*$ && $secs -ge 15 && $secs -le 600 ]]
[[ $label =~ ^[a-zA-Z0-9_-]+$ ]]
B=/sys/class/power_supply/max77779-battery
P=/sys/module/zuma_sleep/parameters
D=/sys/kernel/debug/zuma_sleep
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
alarm=/sys/class/rtc/rtc0/wakealarm
wdt=/sys/module/s3c2410_wdt/parameters/keep_in_suspend
log() { printf '%(%T)T MEAS %s %s\n' -1 "$label" "$*" >>sleep.log; }
fail() { log "aborted $*"; echo "$*" >&2; exit 1; }
slot_ok() { komodo-bootctl check /dev/disk/by-partlabel/devinfo b | grep -Fxq 'slot b successful: yes'; }
modem_off() {
    [[ -f sleep-bringup && ! -d /sys/module/cpif ]] &&
        [[ $(systemctl is-active omamobile-komodo-modem-boot) == inactive ]] &&
        ! systemctl is-active --quiet omamobile-komodo-modem-nosleep
}
panel_off() {
    [[ $(cat /sys/class/drm/card*-*/dpms) == Off ]] &&
        grep -qx 'trigger_masked 1' "$S"
}
on_battery() {
    [[ $(<"$B/status") == Discharging && $(<"$B/capacity") -gt 25 ]]
}
state() { sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$1"; }
stats() { grep -E '^(mode sleep:|memory in sleep:|memory user aoc:)' "$D/fwstats"; }
slot_ok || fail slot
modem_off || fail modem
on_battery || fail battery
[[ -e /dev/acd-debug && -e /sys/bus/platform/drivers/gs201-pcie/13120000.pcie ]] || fail drivers
[[ $(<"$P/keep_display") == Y && $(<"$P/enable") == Y ]] || fail module
[[ $(<"$P/pd_cycle") == 7 && $(<"$P/s2mpu_nr") == 7 ]] || fail domains
[[ $(<"$P/sleep_hint") == 6 && $(<"$P/wakeup_int_en") == $((0x180bf)) ]] || fail mode
disabled=$(awk '$2=="off"{print $1}' "$D/blocks" | paste -sd ' ' -)
[[ $disabled == 'dpuf1 g2d gdc gse mcsc mfc rgbp tnr yuvp aur bw eh ispfe tpu' ]] || fail blocks
[[ $(rfkill -n -o TYPE,SOFT | awk '$1=="bluetooth"{print $2}') == blocked ]] || fail bluetooth
[[ $(state /sys/power/pm_test) == none && -z $(<"$alarm") ]] || fail busy
panel_off || fail display
for f in /sys/class/regulator/*/name; do
    if [[ $(<"$f") == wlan-reg-on ]]; then wlan=${f%/*}/state; break; fi
done
[[ -n ${wlan:-} && $(<"$wlan") == enabled ]] || fail wlan
gw=$(ip -4 route show default | awk '$1=="default" && $4=="dev" && $5~/^wl/ {print $3; exit}')
[[ -n $gw ]] && ping -q -c1 -W1 "$gw" >/dev/null || fail gateway
console=/sys/module/printk/parameters/console_suspend
old_console=$(<"$console")
old_wdt=$(<"$wdt")
old_mode=$(state /sys/power/mem_sleep)
old_deadman=$(<"$P/deadman_s")
old_count=$(awk '/^suspends /{print $2+0}' "$D/status")
[[ $old_count =~ ^[0-9]+$ && -n $old_mode ]] || fail counters
wifi=0 notify=0 armed=0
cleanup() {
    local result=$? i
    trap - EXIT
    set +e
    if (( notify )); then
        ./aocsh.py ap_sleep_notify exiting >/dev/null || result=1
    fi
    if (( armed )); then echo 0 >"$alarm"; fi
    echo "$old_mode" >/sys/power/mem_sleep
    echo "$old_console" >"$console"
    echo "$old_wdt" >"$wdt"
    echo "$old_deadman" >"$P/deadman_s"
    if (( wifi )); then
        ./wifi.sh on
        for (( i=0; i<60; i++ )); do
            if [[ $(<"$wlan") == enabled ]] && ping -q -c1 -W1 "$gw" >/dev/null; then
                echo x >"$D/alive"
                log "wifi up, rc=$result"
                sync -f sleep.log
                exit "$result"
            fi
            sleep 1
        done
        log "no network after bind"
        sync -f sleep.log
        if slot_ok && modem_off; then systemctl reboot; else echo x >"$D/alive"; fi
        exit 1
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo N >"$console"
echo Y >"$wdt"
echo deep >/sys/power/mem_sleep
echo 180 >"$P/deadman_s"
log "start ${secs}s"
wifi=1
./wifi.sh off
[[ $(<"$wlan") == disabled ]] || fail wlan-still-powered
log "wlan-reg-on disabled"
notify=1
./aocsh.py ap_sleep_notify entering >/dev/null
stats >>sleep.log
modem_off && on_battery && panel_off || fail changed
[[ -z $(<"$alarm") ]] || fail alarm-busy
echo "+$secs" >"$alarm"
armed=1
[[ -n $(<"$alarm") ]] || fail alarm
sync
read -r start _ </proc/uptime
before=$(<"$B/charge_now")
rc=0
echo mem >/sys/power/state || rc=$?
avg=$(<"$B/current_avg")
after=$(<"$B/charge_now")
read -r end _ </proc/uptime
stats >>sleep.log
notify=0
./aocsh.py ap_sleep_notify exiting >/dev/null
log "rc=$rc elapsed=$((${end%.*}-${start%.*}))s first_avg_uA=$avg delta_uAh=$((before-after))"
head -4 "$D/status" >>sleep.log
(( rc == 0 )) || fail suspend
grep -q '^cycle: down 0x7 stuck 0x0 up 0x7 refused 0x0 waits 0 .*plane restored 1$' "$D/status" || fail cycle
awk -v old="$old_count" '
    /^suspends / {fresh=($2+0 == old+1)}
    /^last: SoC/ {ok=($7+0 > $5+0 && $13+0 > $11+0)}
    END {exit !(fresh && ok)}
' "$D/status" || fail no-deep-sleep
