#!/bin/bash
# Komodo bring-up only. Run in a transient system service, independent of SSH.
# Requires an already blanked display with gs_decon.screen_off=1.
set -euo pipefail
secs=${1:-60}
label=${2:-keep}
touch_mode=${3:-keep}
profile=${4-offline}
meter=${KOMODO_METER:-0}
[[ $meter == 0 || ( ( $meter == 1 || $meter == 2 ) && $profile == offline ) ]] || exit 64
bt_power_off=${KOMODO_BT_OFF:-0}
if [[ $profile == offline && -z ${KOMODO_BT_OFF+x} ]]; then bt_power_off=1; fi
[[ $bt_power_off == 0 || ( $bt_power_off == 1 && $profile == offline ) ]] || exit 64
dry=${KOMODO_CORE_TEST:-0}
[[ $dry == 0 || ( $dry == 1 && $profile == offline && $meter == 0 ) ]] || exit 64
if (( $# > 5 )) || [[ ${5-down} != down || ( $profile != offline && $profile != light ) ]]; then
    echo "Supported profiles are 'offline' and 'light' with network 'down' only." >&2
    exit 64
fi
[[ $touch_mode == keep || $touch_mode == off ]]
[[ $secs =~ ^[1-9][0-9]*$ && $secs -ge 15 && $secs -le 600 ]]
[[ $label =~ ^[a-zA-Z0-9_-]+$ ]]
cd /var/lib/k1214
exec 9>/run/zuma-test.lock
flock -n 9 || exit 75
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
cp_online() {
    [[ ! -f sleep-bringup && -d /sys/module/cpif ]] &&
        [[ $(cat /sys/devices/platform/cpif/modem_state) == ONLINE ]] &&
        [[ $(cat /sys/module/pcie_gs201_cp/parameters/elbi_order) == 2 ]] &&
        [[ $(cat /sys/module/cpif/parameters/keep_link_up) == 0 ]] &&
        systemctl is-active --quiet omamobile-komodo-modem &&
        systemctl is-active --quiet omamobile-komodo-modem-nosleep
}
modem_ready() {
    if [[ $profile == offline ]]; then modem_off; return; fi
    local status
    cp_online || return 1
    status=$(cat /sys/kernel/debug/gs201-pcie-cp/status) || return 1
    [[ $status == *"phy 1/0, link 0, atu 0"* && $status == *"faults: 0x0, ctrl irq off"* ]]
}
panel_off() {
    [[ $(cat /sys/class/drm/card*-*/dpms) == Off ]] &&
        grep -qx 'trigger_masked 1' "$S"
}
camera_idle() {
    local dir
    for dir in /sys/kernel/debug/1c0{4,5}0000.csis; do
        grep -qx 'not streaming' "$dir/regs" || return 1
    done
}
on_battery() {
    [[ $(<"$B/status") == Discharging && $(<"$B/capacity") -gt 25 ]]
}
state() { sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$1"; }
stats() { grep -E '^(mode sleep:|memory in sleep:|memory user aoc:)' "$D/fwstats"; }
[[ $(cat /sys/bus/i2c/devices/4-0036/name) == max77779-fg ]] || fail gauge
# MAX77779 QH and QL, read together using one register-pointer selection.
qread() {
    local a b c d
    read -r a b c d < <(i2ctransfer -y -f 4 w1@0x36 0x4d r4) || return 1
    [[ "$a $b $c $d" =~ ^0x[0-9a-fA-F]{2}(" "0x[0-9a-fA-F]{2}){3}$ ]] || return 1
    qval=$(( ((b*256+a)<<16) | (d*256+c) ))
}
[[ $(od -An -tx1 /sys/bus/i2c/devices/4-0036/of_node/shunt-resistor-micro-ohms | tr -d ' ') == 000007d0 ]] || fail shunt
qread || fail coulomb-counter
slot_ok || fail slot
modem_ready || fail modem
[[ $(cat /sys/bus/platform/devices/*ufs*/spm_lvl) == 5 ]] || fail ufs
[[ $(cat /sys/class/udc/*/state) == "not attached" ]] || fail usb
on_battery || fail battery
[[ -e /dev/acd-debug && -e /sys/bus/platform/drivers/gs201-pcie/13120000.pcie ]] || fail drivers
if [[ $profile == light ]]; then
    [[ $(state /sys/power/mem_sleep) == s2idle && $touch_mode == keep && $secs -le 90 ]] || fail light-mode
    [[ $(<"$P/enable") == N && $(<"$P/keep_display") == Y && $(<"$P/pd_cycle") == 0 ]] || fail light-driver
else
    [[ $(<"$P/keep_display") == Y && $(<"$P/enable") == Y ]] || fail module
    [[ $(<"$P/pd_cycle") == $((0x7ffcf)) && $(<"$P/s2mpu_nr") == 13 && ! -e $D/pd_off ]] || fail domains
    [[ $(<"$P/sleep_hint") == 6 && $(<"$P/wakeup_int_en") == $((0x180bf)) ]] || fail mode
    grep -q '^ispfe ON ' "$D/blocks" || fail camera-power
    old_blocks=$(awk '{print $1, $2}' "$D/blocks")
fi
camera_idle || fail camera-active
bt=$(rfkill -n -o TYPE,SOFT | awk '$1=="bluetooth"{print $2}')
[[ $bt == blocked || ( ( $profile == light || $bt_power_off == 1 ) && $bt == unblocked ) ]] || fail bluetooth
bt_driver=/sys/bus/serial/drivers/hci_uart_bcm
if (( bt_power_off )); then
    [[ -L $bt_driver/serial0-0 ]] || fail bt-driver
    grep -zqx 'brcm,bcm4390-bt' "$bt_driver/serial0-0/of_node/compatible" || fail bt-model
fi
# hciN is a symlink in /sys/class. Match its connection children directly.
for conn in /sys/class/bluetooth/hci*/hci*:*; do
    [[ ! -e $conn ]] || fail bluetooth-in-use
done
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
km4() {
    insmod ./km4_check.ko op="$1" || return 1
    rmmod km4_check
}
wake_panel() {
    local a b
    panel_slept=0
    km4 3 || return 1
    a=$(awk '$1=="hw_te_cnt"{print $2}' "$S")
    sleep .25
    b=$(awk '$1=="hw_te_cnt"{print $2}' "$S")
    [[ -n $b && $a != "$b" ]] || return 1
    log "panel TE $a -> $b"
}
[[ -d /sys/module/komodo_amps ]] || fail amps
[[ ! -e /sys/module/komodo_meter && ! -e /sys/module/komodo_rails ]] || fail meter-busy
[[ $meter == 0 || -r ./komodo_meter.ko ]] || fail missing-meter
if grep -qv '^closed$' /proc/asound/card0/pcm*/sub*/status; then fail audio-active; fi
[[ ! -d /sys/module/km4_check && -f km4_check.ko ]] || fail km4
grep -qx Y /sys/module/gs_dsim_cmd/parameters/allow_tx || fail dcs
modprobe drm_display_helper
mix="name='TDM_0_RX Mixer EP6'"
bt_changed=0
bt_unbound=0
restore_bt() {
    local i
    if [[ ! -L $bt_driver/serial0-0 ]]; then
        echo serial0-0 >"$bt_driver/bind" || return 1
    fi
    for (( i=0; i<30; i++ )); do
        if [[ -d /sys/class/bluetooth/hci0 ]]; then
            if [[ $bt == blocked ]]; then rfkill block bluetooth; else rfkill unblock bluetooth; fi
            if rfkill -n -o TYPE,SOFT | grep -Eq "^bluetooth +$bt$"; then
                bt_unbound=0
                log "BT driver restored, requested rfkill=$bt"
                return 0
            fi
        fi
        sleep .2
    done
    return 1
}
route_off=0
restore_route() {
    amixer -q -c0 cset "$mix" on || return 1
    amixer -c0 cget "$mix" | grep -q ': values=on' || return 1
    route_off=0
    log "EP6 route restored"
}
touch_driver=/sys/bus/spi/drivers/synaptics-tcm
touch_off=0
touch_up() {
    if [[ ! -L $touch_driver/spi0.0 ]]; then
        echo spi0.0 >"$touch_driver/bind" || return 1
    fi
    [[ -L $touch_driver/spi0.0 && -d $touch_driver/spi0.0/input ]] || return 1
    touch_off=0
    log "touch ready"
}
touch_rails() {
    local f count=0
    for f in /sys/class/regulator/*/name; do
        case $(<"$f") in
            touch-avdd|touch-vdd)
                log "$(<"$f") $(<"${f%/*}/state")"
                count=$((count+1))
                ;;
        esac
    done
    [[ $count == 2 ]]
}
wifi=0 notify=0 armed=0 panel_slept=0 metering=0 core_test=0
cleanup() {
    local result=$? i
    trap - EXIT
    set +e
    if (( core_test )); then echo none >/sys/power/pm_test || result=1; fi
    if (( metering )); then rmmod komodo_meter || result=1; fi
    if (( notify )); then
        ./aocsh.py ap_sleep_notify exiting >/dev/null || result=1
    fi
    if (( route_off )); then restore_route || result=1; fi
    if (( panel_slept )); then wake_panel || { result=1; log "panel restore failed"; }; fi
    if (( touch_off )); then touch_up || result=1; fi
    if (( bt_unbound )); then restore_bt || { result=1; log 'BT bind failed'; }; fi
    if (( bt_changed )); then rfkill unblock bluetooth || result=1; fi
    if (( armed )) && [[ -n ${ours:-} && $(<"$alarm") == "$ours" ]]; then echo 0 >"$alarm"; fi
    echo "$old_mode" >/sys/power/mem_sleep
    echo "$old_console" >"$console"
    echo "$old_wdt" >"$wdt"
    echo "$old_deadman" >"$P/deadman_s"
    if (( wifi )); then
        ./wifi.sh on
        for (( i=0; i<60; i++ )); do
            if [[ $(<"$wlan") == enabled ]] && ping -q -c1 -W1 "$gw" >/dev/null; then
                echo x >"$D/alive"
                if (( bt_power_off )); then
                    # systemd-rfkill can apply a saved setting after hci0 appears.
                    if [[ $bt == blocked ]]; then rfkill block bluetooth; else rfkill unblock bluetooth; fi
                    rfkill -n -o TYPE,SOFT | grep -Eq "^bluetooth +$bt$" || result=1
                fi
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
if [[ $profile == offline ]]; then echo deep >/sys/power/mem_sleep; fi
if [[ $profile == offline ]]; then echo 180 >"$P/deadman_s"; fi
irq_count() {
    awk '/cs35l41/ {for (i=2; i<=9; i++) n += $i} END {print n+0}' /proc/interrupts
}
irq0=$(irq_count)
log "start ${secs}s profile=$profile core=$dry bt_off=$bt_power_off meter=$meter"
if [[ $bt == unblocked ]]; then
    bt_changed=1
    rfkill block bluetooth
fi
if (( bt_power_off )); then
    rfkill -n -o TYPE,SOFT | grep -Eq '^bluetooth +blocked$' || fail bt-not-blocked
    bt_unbound=1
    echo serial0-0 >"$bt_driver/unbind"
    [[ ! -e $bt_driver/serial0-0 && ! -e /sys/class/bluetooth/hci0 ]] || fail bt-unbind
    log 'BT unbound, power latch released by hci_uart_bcm'
fi
if amixer -c0 cget "$mix" | grep -q ': values=on'; then
    route_off=1
    amixer -q -c0 cset "$mix" off || fail EP6
fi
sleep .25
./aocsh.py audio dsp_state | grep -q 'DSP is IDLE' || fail dsp-busy
log "DSP idle, EP6 changed=$route_off"
panel_slept=1
km4 2 || fail panel-sleep
if [[ $touch_mode == off ]]; then
    [[ -L $touch_driver/spi0.0 && $(<"$touch_driver/spi0.0/power/wakeup") == disabled ]] || fail touch-state
    touch_off=1
    echo spi0.0 >"$touch_driver/unbind"
    touch_rails || fail touch-rails
fi
wifi=1
./wifi.sh off
[[ $(<"$wlan") == disabled ]] || fail wlan-still-powered
log "wlan-reg-on disabled"
notify=1
./aocsh.py ap_sleep_notify entering >/dev/null
if [[ $profile == offline ]]; then stats >>sleep.log; fi
modem_ready && on_battery && panel_off || fail changed
[[ -z $(<"$alarm") ]] || fail alarm-busy
echo "+$secs" >"$alarm"
armed=1
ours=$(<"$alarm")
[[ -n $ours ]] || fail alarm
sync
modem_ready && on_battery && panel_off || fail changed-before-suspend
camera_idle || fail camera-started
[[ $(<"$alarm") == "$ours" ]] || fail alarm-changed
if (( dry )); then
    core_test=1
    echo core >/sys/power/pm_test
fi
if (( meter )); then
    insmod ./komodo_meter.ko awake=0 external="$((meter-1))" || fail meter-start
    metering=1
fi
rtc_before=$(</sys/class/rtc/rtc0/since_epoch)
before=$(<"$B/charge_now")
qread || fail q-start
q0=$qval
read -r start _ </proc/uptime
rc=0
if [[ $profile == light ]]; then
    echo freeze >/sys/power/state || rc=$?
else
    echo mem >/sys/power/state || rc=$?
fi
avg=$(<"$B/current_avg")
read -r end _ </proc/uptime
if (( core_test )); then
    echo none >/sys/power/pm_test
    core_test=0
fi
if qread; then
    diff=$(( (q0-qval+2147483648 & 4294967295)-2147483648 ))
    estimate=$(awk -v d="$diff" -v a="$start" -v b="$end" 'BEGIN { if (b>a) printf "%.2f", d*2.5/65536*3600/(b-a); else print "n/a" }')
    log "QH.QL delta=$diff interval=$start..$end mean_mA=$estimate"
fi
rtc_after=$(</sys/class/rtc/rtc0/since_epoch)
log "RTC duration $((rtc_after-rtc_before))s"
if (( metering )); then
    sample=$(cat /sys/module/komodo_meter/parameters/sample) || fail meter-read
    rmmod komodo_meter || fail meter-stop
    metering=0
    while IFS= read -r line; do log "ODPM $line"; done <<<"$sample"
fi
after=$(<"$B/charge_now")
if [[ $profile == offline ]]; then stats >>sleep.log; fi
./aocsh.py ap_sleep_notify exiting >/dev/null
notify=0
if (( route_off )); then restore_route || fail EP6-restore; fi
log "rc=$rc elapsed=$((${end%.*}-${start%.*}))s first_avg_uA=$avg delta_uAh=$((before-after))"
sync -f sleep.log
(( rc == 0 )) || fail suspend
if [[ $profile == light ]]; then
    log "wake IRQ $(cat /sys/power/pm_wakeup_irq 2>/dev/null || true)"
else
    head -6 "$D/status" >>sleep.log
    [[ $(awk '{print $1, $2}' "$D/blocks") == "$old_blocks" ]] || fail domain-restore
    grep -q '^cycle: down 0x7ffcf stuck 0x0 up 0x7ffcf refused 0x0 waits 0 .*plane restored 1$' "$D/status" || fail cycle
    grep -qx 'restored interfaces: 0x1fff' "$D/status" || fail interfaces
    awk -v old="$old_count" -v dry="$dry" '
        /^suspends / {fresh=($2+0 == old+1)}
        /^last: SoC/ {ok=dry ? ($7+0 == $5+0) : ($7+0 > $5+0 && $13+0 > $11+0)}
        END {exit !(fresh && ok)}
    ' "$D/status" || fail no-deep-sleep
fi
wake_panel || fail panel-wake
if (( touch_off )); then touch_up || fail touch-rebind; touch_rails; fi
irq1=$(irq_count)
if [[ $profile == light ]]; then cp_online || fail modem-after; log "CP ONLINE after sleep"; fi
log "amp interrupts $irq0 -> $irq1"
(( irq1 - irq0 < 30 )) || fail amp-irq
