#!/bin/bash
# st.sh LEVEL [SECONDS]: one suspend-to-RAM ("deep") attempt.
# LEVEL = freezer|devices|platform|processors|core (dry runs, the kernel stops there and comes back) or real
# real: Wi-Fi is taken down for the sleep and brought back after it; no network 90 s after the wake-up = reboot.
L=/var/lib/k1214/sleep.log
lvl=$1; secs=${2:-20}
B=/sys/class/power_supply/max77779-battery
log(){ echo "$(date +%T) $*" >> $L; sync; }
echo 1 > /sys/module/s3c2410_wdt/parameters/keep_in_suspend
echo N > /sys/module/printk/parameters/console_suspend
echo deep > /sys/power/mem_sleep
if [ "$lvl" = real ]; then
  echo none > /sys/power/pm_test
  /var/lib/k1214/wifi.sh off
  echo 0 > /sys/class/rtc/rtc0/wakealarm; echo +$secs > /sys/class/rtc/rtc0/wakealarm
  echo ${DEADMAN:-120} > /sys/module/zuma_sleep/parameters/deadman_s
else
  echo $lvl > /sys/power/pm_test
fi
c0=$(cat $B/charge_now); t0=$(date +%s); u0=$(cut -d. -f1 /proc/uptime)
log "try $lvl ${secs}s: charge $c0 uptime $u0 $(cat $B/status)"
echo mem > /sys/power/state; rc=$?
t1=$(date +%s); c1=$(cat $B/charge_now); u1=$(cut -d. -f1 /proc/uptime)
log "back rc=$rc: wall $((t1-t0))s uptime +$((u1-u0))s charge $c1 delta $((c0-c1)) uAh; $(head -3 /sys/kernel/debug/zuma_sleep/status | tr "\n" ";")"
echo none > /sys/power/pm_test
dmesg | grep -E "PM: |zuma-sleep|psci:|Disabling non-boot|Enabling non-boot|is up|watchdog|[Ff]ailed to (suspend|resume)|returns -|took [0-9]+ msecs|ufs|phy" | tail -${TAIL:-14} | cut -c1-170 >> $L; sync
if [ "$lvl" = real ]; then
  /var/lib/k1214/wifi.sh on
  r=$(/var/lib/k1214/wifi.sh wait 90); log "network: $r"
  case "$r" in up*) ;; *) log "no network: rebooting"; systemctl reboot; exit 1 ;; esac
fi
echo x > /sys/kernel/debug/zuma_sleep/alive
sleep 5
log "after: wifi $(cat /sys/class/net/wl*/operstate 2>/dev/null) ufs $(touch /var/lib/k1214/.t && echo ok) dpms $(cat /sys/class/drm/card*-*/dpms | tr "\n" " ") failed-units $(systemctl --failed --no-legend | wc -l)"
exit $rc
