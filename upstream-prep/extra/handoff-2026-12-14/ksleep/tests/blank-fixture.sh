# Loaded via BASH_ENV only by the unprivileged, isolated test runner.
: "${FAKE_ROOT:?}"
root=$FAKE_ROOT
sys=$root/sys
mod=$sys/module
p=$mod/zuma_sleep/parameters
d=$sys/kernel/debug/zuma_sleep
stats_file=$sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
dpms_file=$sys/class/drm/card1-DSI-1/dpms
cp_file=$sys/devices/platform/cpif/modem_state
key_file=$sys/bus/platform/devices/gpio-keys/power/wakeup_active_count
rtc=$sys/class/rtc/rtc0
wlan_file=$sys/class/regulator/r1/state
port=$sys/bus/platform/drivers/gs201-pcie
bt_dir=$sys/bus/serial/drivers/hci_uart_bcm
event() { printf '%s\n' "$*" >>"$root/events"; }
put() { printf '%s\n' "$2" >"$1"; }
publish_change() {
    local state=$root/run/omamobile-sit/state.json
    put "$state.tmp" '{"changed":true}'
    mv "$state.tmp" "$state"
}
touch_irq=$sys/kernel/irq/116
touch_activity() {
    # Last CPU wraps without changing DPMS, frames, gpio-keys or wakeup_count.
    put "$touch_irq/per_cpu_count" '98,0,0,0,0,0,0,0'
    event touch
}
if [[ $0 == */deep-test.sh ]]; then
    case $FAULT in
        touch-handoff) touch_activity ;;
        touch-no-baseline) unset KOMODO_BLANK_TOUCH ;;
        phone-handoff) put "$root/phone" changed ;;
        phone-no-baseline) unset KOMODO_BLANK_PHONE ;;
    esac
fi
display_stats() {
    printf 'trigger_masked %s\nframe_done %s\nhw_te_cnt 0x%08x\nflip_timeouts 0\n' "$1" "$2" "$3" >"$stats_file"
}
sleep() {
    if [[ -e $root/waking ]]; then
        if [[ $FAULT != te-stuck ]]; then display_stats 1 30 200; fi
    elif [[ $(<"$dpms_file") == On && ! -e $root/blank ]]; then
        if [[ $FAULT == touch-lit && ! -e $root/once ]]; then
            put "$root/once" 1
            touch_activity
            return 0
        fi
        put "$dpms_file" Off
        put "$root/blank" 1
        display_stats 1 30 120
        if [[ $FAULT == touch-edge ]]; then touch_activity; fi
    elif [[ -e $root/blank && ! -d $mod/komodo_amps ]]; then
        case $FAULT in
            touch-grace) touch_activity ;;
            phone-grace) put "$root/phone" changed ;;
            touch-other) put "$sys/kernel/irq/118/per_cpu_count" '1,0,0,0,0,0,0,0' ;;
            reawake) put "$dpms_file" On ;;
            framejump) display_stats 1 32 120 ;;
            keyjump) put "$key_file" 11 ;;
            unmask) display_stats 0 30 120 ;;
            badkey) put "$sys/bus/platform/devices/gpio-keys/power/wakeup" disabled ;;
            low) put "$sys/class/power_supply/max77779-battery/capacity" 21 ;;
            no-modem) put "$cp_file" OFFLINE ;;
        esac
    fi
    return 0
}
komodo-bootctl() { [[ $FAULT != badslot ]] && printf 'slot b successful: yes\n'; }
systemctl() {
    if [[ $1 == reboot ]]; then event reboot; return 1; fi
    [[ $1 == is-active ]] || return 1
    if [[ $PROFILE == offline ]]; then
        [[ $2 == --quiet ]] || printf 'inactive\n'
        return 3
    fi
    return 0
}
ip() { printf 'default via 192.0.2.1 dev wlan0\n'; }
ping() {
    [[ $(<"$wlan_file") == enabled ]] || return 1
    [[ $FAULT != lost-route || ! -e $root/aoc ]]
}
rfkill() {
    case $1 in
        -n) printf 'bluetooth  %s\n' "$(<"$root/bt")" ;;
        block|unblock) put "$root/bt" "${1}ed"; event "bt-$1" ;;
    esac
}
amixer() {
    if [[ $1 == -q ]]; then
        put "$root/mix" "$5"
        event "mix-$5"
    else
        [[ $FAULT != mixer-read ]] || return 1
        printf ': values=%s\n' "$(<"$root/mix")"
    fi
}
modprobe() { mkdir -p "$mod/$1"; event "modprobe-$1"; }
insmod() {
    local module=${1#./}
    module=${module%.ko}
    module=${module%-vt}
    event "load-$module"
    if [[ $module == zuma_sleep && $FAULT == fail-driver ]]; then return 1; fi
    mkdir "$mod/$module" || return 1
    case $module in
        komodo_amps)
            if [[ $FAULT == touch-amps ]]; then touch_activity; fi
            if [[ $FAULT == term-amps ]]; then kill -TERM "$BASHPID"; fi ;;
        zuma_sleep)
            if [[ $FAULT == touch-driver ]]; then touch_activity; fi
            mkdir "$p"
            put "$p/deadman_s" 0
            put "$p/keep_display" Y
            if [[ $PROFILE == light ]]; then
                [[ $* == *enable=0* && $* == *pd_cycle=0* ]] || return 1
                put "$p/enable" N; put "$p/pd_cycle" 0
            else
                [[ $* == *pd_cycle=0x7ffcf* && $* != *cp_trial* ]] || return 1
                put "$p/enable" Y; put "$p/pd_cycle" "$((0x7ffcf))"
                put "$p/sleep_hint" 6; put "$p/wakeup_int_en" "$((0x180bf))"
                put "$p/s2mpu_nr" 13
            fi
            if [[ $FAULT == term-driver ]]; then kill -TERM "$BASHPID"; fi ;;
        km4_check)
            if [[ $2 == op=2 ]]; then
                event panel-off; put "$root/panel" off
                if [[ $FAULT == touch-panel ]]; then touch_activity; fi
                if [[ $FAULT == phone-panel ]]; then put "$root/phone" busy; fi
                if [[ $FAULT == term-panel ]]; then kill -TERM "$BASHPID"; fi
            else
                event panel-on; put "$root/panel" on; put "$root/waking" 1
            fi ;;
        komodo_meter)
            mkdir "$mod/$module/parameters"
            put "$mod/$module/parameters/sample" 'test=1'
            if [[ $FAULT == term-meter ]]; then kill -TERM "$BASHPID"; fi ;;
        *) return 1 ;;
    esac
}
rmmod() {
    event "unload-$1"
    [[ -d $mod/$1 ]] || return 1
    if [[ $1 == zuma_sleep ]]; then
        event "final-deadman-$(<"$p/deadman_s")"
        if [[ $FAULT == fail-unload ]]; then return 1; fi
    fi
    mv "$mod/$1" "$(mktemp -d "$root/unloaded.XXXXXX")/"
}
sync() {
    if [[ $# == 0 ]]; then
        case $FAULT in
            term-sync) kill -TERM "$BASHPID" ;;
            touch-sync) touch_activity ;;
            phone-sync) put "$root/phone" changed ;;
            term-parent) kill -TERM "$PPID"; /bin/sleep .04 ;;
            late-camera) put "$sys/kernel/debug/1c040000.csis/regs" streaming ;;
            late-screen) put "$dpms_file" On ;;
            late-cp) put "$cp_file" OFFLINE ;;
            late-alarm) put "$rtc/wakealarm" 99999 ;;
            late-button) put "$key_file" 11 ;;
            lost-route) put "$dpms_file" On ;;
            count-malformed) put "$sys/power/wakeup_count" '42x' ;;
            late-power) put "$sys/class/power_supply/max77779-battery/status" Charging ;;
        esac
    fi
    return 0
}
i2ctransfer() {
    if [[ -s $rtc/wakealarm && ! -s $root/slept ]]; then
        case $FAULT in
            touch-last) touch_activity ;;
            phone-late) publish_change ;;
            touch-lost) rm "$touch_irq/per_cpu_count" ;;
            touch-rebound) put "$touch_irq/actions" 'another' ;;
            touch-blocked) put "$root/touch/input/input7/inhibited" 1 ;;
            last-screen) put "$dpms_file" On ;;
            last-frame) display_stats 1 32 120 ;;
            last-audio) put "$root/proc/asound/card0/pcm0/sub0/status" running ;;
            last-alarm) put "$rtc/wakealarm" 99999 ;;
            alarm-expired) put "$rtc/since_epoch" 1030 ;;
            bad-rtc) put "$rtc/since_epoch" 'unknown' ;;
            last-cp) put "$cp_file" OFFLINE ;;
            last-front) put "$sys/kernel/debug/1c0a0000.csis/regs" streaming ;;
            last-tele) put "$sys/kernel/debug/1c060000.csis/regs" streaming ;;
            last-key) put "$sys/bus/platform/devices/gpio-keys/power/wakeup" disabled ;;
            last-pm) put "$sys/power/pm_test" '[devices] none core' ;;
            last-usb) put "$sys/class/udc/control/state" configured ;;
            last-bt) put "$root/bt" unblocked ;;
            cpif-back) mkdir -p "$mod/cpif" ;;
            dry-lost) put "$sys/power/pm_test" '[none]' ;;
            last-wlan) put "$wlan_file" enabled ;;
            last-wake) put "$sys/power/wakeup_count" 42; put "$root/count" 42 ;;
        esac
    fi
    if [[ -s $root/slept ]]; then
        if [[ $FAULT == q-end ]]; then return 1; fi
        printf '0x12 0x34 0x56 0x58\n'
    else
        printf '0x12 0x34 0x56 0x78\n'
    fi
}
echo() {
    local out=/proc/self/fd/1
    if [[ $out -ef $sys/power/state ]]; then
        event "state-$1"
        [[ ! -e $root/slept ]] || return 1
        put "$root/slept" "$1"
        if [[ $FAULT == fail-suspend ]]; then return 1; fi
        put "$root/proc/uptime" '131.50 0.00'
        put "$rtc/since_epoch" 1030
        if [[ $1 == mem ]]; then
            local n=1 m=1
            if [[ $(<"$sys/power/pm_test") == *'[core]'* ]]; then n=0; m=0; fi
            if [[ $FAULT == mif-down ]]; then m=1; fi
            if [[ $FAULT == malformed-stats ]]; then m=""; fi
            printf 'suspends 1, the SoC slept %s, stayed up 0\nlast: SoC down count 0 -> %s, memory down count 0 -> %s\ncycle: down 0x7ffcf stuck 0x0 up 0x7ffcf refused 0x0 waits 0 last 0x0 plane restored 1\nrestored interfaces: 0x1fff\n' "$n" "$n" "$m" >"$d/status"
        fi
        if [[ $FAULT == cp-lost ]]; then put "$cp_file" OFFLINE; fi
    elif [[ $out -ef $sys/power/wakeup_count ]]; then
        event "accept-$1"
        if [[ $FAULT == wake-refused || $1 != "$(<"$root/count")" ]]; then return 1; fi
        builtin echo "$1"
        if [[ $FAULT == touch-commit ]]; then touch_activity; fi
        if [[ $FAULT == phone-commit ]]; then publish_change; fi
    elif [[ $out -ef $sys/power/mem_sleep || $out -ef $sys/power/pm_test ]]; then
        event "mode-$1"
        builtin echo "[$1]"
        if [[ $FAULT == term-mode && $1 == deep ]]; then kill -TERM "$BASHPID"; fi
    elif [[ $out -ef $rtc/wakealarm ]]; then
        if [[ $1 != 0 ]]; then
            event alarm-set
            if [[ $FAULT == arm-replaced ]]; then
                builtin echo 99999
            elif [[ $1 == +* ]]; then
                builtin echo "$((1000+${1#+}))"
            else
                builtin echo "$1"
            fi
            if [[ $FAULT == term-alarm ]]; then kill -TERM "$BASHPID"; fi
        else
            event alarm-clear
        fi
    elif [[ $out -ef $port/unbind ]]; then
        event wifi-off
        mv "$port/$1" "$root/port-off"
        put "$wlan_file" disabled
    elif [[ $out -ef $port/bind ]]; then
        event wifi-on
        mv "$root/port-off" "$port/$1"
        put "$wlan_file" enabled
    elif [[ $out -ef $bt_dir/unbind ]]; then
        event bt-uart-unbind
        mv "$bt_dir/serial0-0" "$root/serial-off"
        mv "$sys/class/bluetooth/hci0" "$root/hci-off"
    elif [[ $out -ef $bt_dir/bind ]]; then
        mv "$root/serial-off" "$bt_dir/serial0-0"
        mv "$root/hci-off" "$sys/class/bluetooth/hci0"
    else
        builtin echo "$@"
    fi
}
