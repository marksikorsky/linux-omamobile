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
# Unbinding hci_uart_bcm while receiving on #8 can hang the UART.
[[ ${KOMODO_BT_OFF:-0} == 0 ]] || exit 64
dry=${KOMODO_CORE_TEST:-0}
[[ $dry == 0 || ( $dry == 1 && $profile == offline && $meter == 0 ) ]] || exit 64
if (( $# > 5 )) || [[ ${5-down} != down || ( $profile != offline && $profile != light ) ]]; then
    echo "Supported profiles are 'offline' and 'light' with network 'down' only." >&2
    exit 64
fi
[[ $touch_mode == keep || $touch_mode == off ]]
[[ $secs =~ ^[1-9][0-9]{1,2}$ && $secs -ge 15 && $secs -le 600 ]] || exit 64
[[ $label =~ ^[a-zA-Z0-9_-]+$ ]]
cd /var/lib/k1214
# sleep-on-blank holds the same lock while it owns the modules. An
# independent launch must acquire the lock too, even if fd 9 is in use.
if [[ ! /proc/self/fd/9 -ef /run/zuma-test.lock ]]; then
    exec 9>/run/zuma-test.lock
fi
flock -n 9 || exit 75
[[ -x ./wifi.sh && -x ./aocsh.py ]]
B=/sys/class/power_supply/max77779-battery
P=/sys/module/zuma_sleep/parameters
D=/sys/kernel/debug/zuma_sleep
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
alarm=/sys/class/rtc/rtc0/wakealarm
epoch=/sys/class/rtc/rtc0/since_epoch
wdt=/sys/module/s3c2410_wdt/parameters/keep_in_suspend
key=/sys/bus/platform/devices/gpio-keys/power/wakeup
screen=/sys/module/gs_decon/parameters/screen_off
wakeup=/sys/power/wakeup_count
frame=${KOMODO_BLANK_FRAME-}
if [[ -z $frame ]]; then frame=$(awk '$1=="frame_done"{print $2}' "$S"); fi
# Per-device wakeup_count only counts events while PM checks are enabled.
# active_count also sees a short key press and release during preparation.
keys=${KOMODO_BLANK_KEYS-}
if [[ -z $keys ]]; then keys=$(<"${key}_active_count"); fi
[[ $frame =~ ^[0-9]+$ && $keys =~ ^[0-9]+$ ]]
log() { printf '%(%T)T MEAS %s %s\n' -1 "$label" "$*" >>sleep.log; }
fail() { log "aborted $*"; echo "$*" >&2; exit 1; }
# A child must keep the parent's baseline. Otherwise a touch just before
# exec would silently become the new "quiet" sample. A standalone test
# can still explicitly unbind touch on the offline profile.
source ./touch-guard.sh
if [[ -v KOMODO_BLANK_FRAME || -v KOMODO_BLANK_KEYS || -v KOMODO_BLANK_TOUCH ]]; then
    [[ $touch_mode == keep && -n ${KOMODO_BLANK_FRAME-} && -n ${KOMODO_BLANK_KEYS-} &&
       -n ${KOMODO_BLANK_TOUCH-} ]] || fail incomplete-blank
fi
if [[ $touch_mode == keep ]]; then
    touch_init || fail touch-unavailable
    touch_start=${KOMODO_BLANK_TOUCH-$touch_stamp}
    [[ $touch_stamp == "$touch_start" ]] || fail touch-changed
fi
touch_idle() { [[ $touch_mode == off ]] || touch_quiet; }
if [[ $profile == light ]]; then
    phone=$(./phone_idle.py) || fail phone-unavailable
    [[ $phone =~ ^[0-9a-f]{64}$ ]] || fail phone-invalid
    if [[ -v KOMODO_BLANK_FRAME || -v KOMODO_BLANK_PHONE ]]; then
        [[ $phone == "${KOMODO_BLANK_PHONE-}" ]] || fail phone-changed
    fi
fi
phone_idle() {
    [[ $profile == light ]] || return 0
    local current
    current=$(./phone_idle.py) && [[ $current == "$phone" ]]
}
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
    [[ $(<"$key") == enabled && $(<"${key}_active_count") == "$keys" && $(<"$screen") == 1 &&
        $(cat /sys/class/drm/card*-*/dpms) == Off ]] &&
        awk -v frame="$frame" '
            $1=="frame_done" && $2==frame {same=1}
            $1=="trigger_masked" && $2==1 {masked=1}
            END {exit !(same && masked)}
        ' "$S" && touch_idle
}
audio_idle() {
    local pcm
    for pcm in /proc/asound/card0/pcm*/sub*/status; do
        [[ -r $pcm && $(<"$pcm") == closed ]] || return 1
    done
}
camera_idle() {
    local dir debug=/sys/kernel/debug
    # Links 0 and 1 are always required. A newly enabled receiver must
    # expose its status too, even if it has not yet bound to a sensor.
    [[ -d $debug/1c040000.csis && -d $debug/1c050000.csis ]] || return 1
    for dir in /sys/bus/platform/devices/1c*.csis; do
        [[ -e $dir || -L $dir ]] || continue
        [[ -d $debug/${dir##*/} ]] || return 1
    done
    for dir in "$debug"/1c*.csis; do
        [[ -r $dir/regs && $(<"$dir/regs") == 'not streaming' ]] || return 1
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
[[ $bt == blocked || $bt == unblocked ]] || fail bluetooth
bt_driver=/sys/bus/serial/drivers/hci_uart_bcm
[[ -L $bt_driver/serial0-0 && -d /sys/class/bluetooth/hci0 ]] || fail bt-driver
grep -zqx 'brcm,bcm4390-bt' "$bt_driver/serial0-0/of_node/compatible" || fail bt-model
check_bt_blocked() {
    [[ -L $bt_driver/serial0-0 && -d /sys/class/bluetooth/hci0 ]] || fail bt-driver
    rfkill -n -o TYPE,SOFT | grep -Eq '^bluetooth +blocked$' || fail bt-not-blocked
}
# hciN is a symlink in /sys/class. Match its connection children directly.
for conn in /sys/class/bluetooth/hci*/hci*:*; do
    [[ ! -e $conn ]] || fail bluetooth-in-use
done
[[ $(state /sys/power/pm_test) == none && -r $alarm && -z $(<"$alarm") ]] || fail busy
[[ -r $wakeup && -w $wakeup ]] || fail wakeup-counter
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
old_count=$(awk '/^suspends / && $2 ~ /^[0-9]+,$/{print $2+0}' "$D/status")
[[ $old_count =~ ^[0-9]+$ && ( $old_mode == s2idle || $old_mode == deep ) ]] || fail counters
if (( dry )); then [[ $old_mode == s2idle ]] || fail dry-mode; fi
km4_loaded=0
km4() {
    insmod ./km4_check.ko op="$1" || return 1
    km4_loaded=1
    rmmod km4_check || return 1
    km4_loaded=0
}
wake_panel() {
    local a b
    panel_slept=0
    km4 3 || return 1
    a=$(awk '$1=="hw_te_cnt"{print $2}' "$S")
    sleep .25
    b=$(awk '$1=="hw_te_cnt"{print $2}' "$S")
    [[ $a =~ ^0x[0-9a-fA-F]+$ && $b =~ ^0x[0-9a-fA-F]+$ && $a != "$b" ]] || return 1
    log "panel TE $a -> $b"
}
[[ -d /sys/module/komodo_amps ]] || fail amps
[[ ! -e /sys/module/komodo_meter && ! -e /sys/module/komodo_rails ]] || fail meter-busy
[[ $meter == 0 || -r ./komodo_meter.ko ]] || fail missing-meter
audio_idle || fail audio-active
[[ ! -d /sys/module/km4_check && -f km4_check.ko ]] || fail km4
grep -qx Y /sys/module/gs_dsim_cmd/parameters/allow_tx || fail dcs
mix="name='TDM_0_RX Mixer EP6'"
mix_state=$(amixer -c0 cget "$mix" | awk '$1==":" && $2~/^values=(on|off)$/{print substr($2,8)}') || fail EP6-read
[[ $mix_state == on || $mix_state == off ]] || fail EP6-state
bt_changed=0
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
mode_changed=0 helper=0 stopped=0 resumed=0
check_cancel() { (( !stopped )) || exit 130; }
restore_mode() {
    if (( mode_changed )); then
        echo "$old_mode" >/sys/power/mem_sleep || return 1
        [[ $(state /sys/power/mem_sleep) == "$old_mode" ]] || return 1
        mode_changed=0
    fi
    if (( core_test )); then
        # Keep the core test in force until s2idle is back.
        [[ $(state /sys/power/mem_sleep) == s2idle ]] || return 1
        echo none >/sys/power/pm_test || return 1
        [[ $(state /sys/power/pm_test) == none ]] || return 1
        core_test=0
    fi
}
cleanup() {
    local result=$? i
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    if (( stopped )); then result=130; fi
    restore_mode || { result=1; log 'power mode restore failed'; }
    if (( armed )) && [[ -n ${ours:-} && $(<"$alarm") == "$ours" ]]; then
        echo 0 >"$alarm" || result=1
    fi
    if (( metering )); then rmmod komodo_meter || result=1; fi
    if (( notify )); then
        ./aocsh.py ap_sleep_notify exiting >/dev/null || result=1
    fi
    if (( route_off )); then restore_route || result=1; fi
    if (( km4_loaded )); then rmmod km4_check || result=1; fi
    if (( panel_slept )); then wake_panel || { result=1; log "panel restore failed"; }; fi
    if (( helper )); then rmmod drm_display_helper || result=1; fi
    if (( touch_off )); then touch_up || result=1; fi
    if (( bt_changed )); then rfkill unblock bluetooth || result=1; fi
    echo "$old_console" >"$console" || result=1
    echo "$old_wdt" >"$wdt" || result=1
    echo "$old_deadman" >"$P/deadman_s" || result=1
    if (( wifi )); then
        ./wifi.sh on || result=1
        for (( i=0; i<60; i++ )); do
            if [[ -e /sys/bus/platform/drivers/gs201-pcie/13120000.pcie &&
                  $(<"$wlan") == enabled ]] && ping -q -c1 -W1 "$gw" >/dev/null; then
                echo x >"$D/alive" || result=1
                rfkill -n -o TYPE,SOFT | grep -Eq "^bluetooth +$bt$" || result=1
                log "wifi up, rc=$result"
                sync -f sleep.log
                exit "$result"
            fi
            sleep 1
        done
        log "no network after bind"
        sync -f sleep.log
        if [[ $profile == offline ]] && (( resumed && !dry && !stopped )) && slot_ok && modem_off; then
            systemctl reboot
        else
            echo x >"$D/alive"
        fi
        exit 1
    fi
    exit "$result"
}
trap cleanup EXIT
# Don't lose ownership of a just-created module or alarm to a pending signal.
trap 'stopped=1' INT TERM HUP
if [[ ! -d /sys/module/drm_display_helper ]]; then
    modprobe drm_display_helper
    if [[ -d /sys/module/drm_display_helper ]]; then helper=1; fi
fi
check_cancel
echo N >"$console"
echo Y >"$wdt"
if (( dry )); then
    core_test=1
    echo core >/sys/power/pm_test
    [[ $(state /sys/power/pm_test) == core ]] || fail core-mode
fi
if [[ $profile == offline ]]; then
    mode_changed=1
    echo deep >/sys/power/mem_sleep
    echo 180 >"$P/deadman_s"
fi
irq_count() {
    awk '/cs35l41/ {for (i=2; i<=9; i++) n += $i} END {print n+0}' /proc/interrupts
}
irq0=$(irq_count)
log "start ${secs}s profile=$profile core=$dry bt_uart=retained meter=$meter"
if [[ $bt == unblocked ]]; then
    bt_changed=1
    rfkill block bluetooth
fi
check_bt_blocked
check_cancel
if [[ $mix_state == on ]]; then
    route_off=1
    amixer -q -c0 cset "$mix" off || fail EP6
fi
sleep .25
./aocsh.py audio dsp_state | grep -q 'DSP is IDLE' || fail dsp-busy
log "DSP idle, EP6 changed=$route_off"
check_cancel
phone_idle || fail phone-before-panel
panel_off && audio_idle || fail activity
panel_slept=1
km4 2 || fail panel-sleep
check_cancel
touch_idle || fail touch-after-panel
if [[ $touch_mode == off ]]; then
    [[ -L $touch_driver/spi0.0 && $(<"$touch_driver/spi0.0/power/wakeup") == disabled ]] || fail touch-state
    touch_off=1
    echo spi0.0 >"$touch_driver/unbind"
    touch_rails || fail touch-rails
fi
phone_idle || fail phone-before-wifi
if [[ $profile == light ]]; then
    panel_off && audio_idle || fail activity-before-wifi
fi
check_cancel
wifi=1
./wifi.sh off
[[ $(<"$wlan") == disabled ]] || fail wlan-still-powered
log "wlan-reg-on disabled"
check_cancel
notify=1
./aocsh.py ap_sleep_notify entering >/dev/null
if [[ $profile == offline ]]; then stats >>sleep.log; fi
check_cancel
modem_ready && on_battery && panel_off || fail changed
[[ -z $(<"$alarm") ]] || fail alarm-busy
now=$(<"$epoch")
[[ $now =~ ^[1-9][0-9]*$ ]] || fail rtc
# Remember the requested value before the write. A replacement between
# write and readback must never be adopted as our own alarm.
ours=$((now + secs))
echo "$ours" >"$alarm" || fail alarm-busy
armed=1
[[ $(<"$alarm") == "$ours" ]] || fail alarm-changed
check_cancel
sync
check_cancel
modem_ready && on_battery && panel_off || fail changed-before-suspend
camera_idle || fail camera-started
[[ $(<"$alarm") == "$ours" ]] || fail alarm-changed
if (( meter )); then
    insmod ./komodo_meter.ko awake=0 external="$((meter-1))" || fail meter-start
    metering=1
fi
check_cancel
if [[ $profile == light ]]; then
    # sitd replaces state.json atomically. Keep the old inode open across
    # the last checks, including wakeup_count, to catch a late publication.
    phone_state=/run/omamobile-sit/state.json
    exec {phone_fd}<"$phone_state" || fail phone-state
    phone_idle || fail phone-before-suspend
fi
check_cancel
# Read before the final checks, then commit this exact count immediately
# before suspend. The kernel rejects a racing wakeup or aborts the transition.
wakes=$(timeout 2 cat "$wakeup") || fail wakeup-pending
[[ $wakes =~ ^[0-9]+$ ]] || fail wakeup-count
before=$(<"$B/charge_now")
qread || fail q-start
read -r start _ </proc/uptime
q0=$qval
modem_ready && on_battery && audio_idle || fail last-activity
[[ $(<"$wlan") == disabled && ! -e /sys/bus/platform/drivers/gs201-pcie/13120000.pcie ]] || fail wlan-back
[[ $(cat /sys/class/udc/*/state) == "not attached" ]] || fail usb-back
check_bt_blocked
expected_test=none
if (( dry )); then expected_test=core; fi
expected_mode=s2idle
if [[ $profile == offline ]]; then expected_mode=deep; fi
[[ $(state /sys/power/pm_test) == "$expected_test" &&
   $(state /sys/power/mem_sleep) == "$expected_mode" ]] || fail power-mode-changed
rtc_before=$(<"$epoch")
[[ $rtc_before =~ ^[1-9][0-9]*$ && $rtc_before -ge $now && $rtc_before -lt $ours &&
   $(<"$alarm") == "$ours" ]] || fail alarm-lost
camera_idle || fail last-camera
panel_off || fail screen-back
rc=0
check_cancel
echo "$wakes" >"$wakeup" || fail wakeup-race
check_cancel
# Before the driver enters its suspend callback, a touch IRQ does not
# necessarily advance wakeup_count. Check again without an external command.
touch_idle || fail touch-before-suspend
if [[ $profile == light ]]; then
    [[ /proc/self/fd/$phone_fd -ef $phone_state ]] || fail phone-state-changed
    echo freeze >/sys/power/state || rc=$?
    exec {phone_fd}<&-
else
    echo mem >/sys/power/state || rc=$?
fi
if (( rc == 0 )); then resumed=1; fi
qok=0
if (( resumed )) && qread; then qok=1; fi
read -r end _ </proc/uptime
avg=$(<"$B/current_avg")
restore_mode || fail mode-restore
if (( qok )); then
    diff=$(( (q0-qval+2147483648 & 4294967295)-2147483648 ))
    estimate=$(awk -v d="$diff" -v a="$start" -v b="$end" 'BEGIN { if (b>a) printf "%.2f", d*2.5/65536*3600/(b-a); else print "n/a" }')
    log "QH.QL delta=$diff interval=$start..$end mean_mA=$estimate"
fi
rtc_after=$(<"$epoch")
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
        /^suspends / {rows++; fresh=($2 ~ /^[0-9]+,$/ && $2+0 == old+1)}
        /^last: SoC/ {
            lines++
            if ($0 !~ /^last: SoC down count [0-9]+ -> [0-9]+, memory down count [0-9]+ -> [0-9]+$/) exit
            ok=dry ? ($7+0 == $5+0 && $13+0 == $11+0) : ($7+0 > $5+0 && $13+0 > $11+0)
        }
        END {exit !(rows==1 && lines==1 && fresh && ok)}
    ' "$D/status" || fail no-deep-sleep
fi
wake_panel || fail panel-wake
if (( touch_off )); then touch_up || fail touch-rebind; touch_rails; fi
irq1=$(irq_count)
if [[ $profile == light ]]; then cp_online || fail modem-after; log "CP ONLINE after sleep"; fi
log "amp interrupts $irq0 -> $irq1"
(( irq1 - irq0 < 30 )) || fail amp-irq
(( qok )) || fail q-end
