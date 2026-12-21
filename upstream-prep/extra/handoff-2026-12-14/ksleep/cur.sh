#!/bin/bash
B=/sys/class/power_supply/max77779-battery
while :; do echo "$(date +%s.%3N) $(cat $B/current_now) $(cat $B/current_avg) $(cat $B/charge_now)"; sleep 0.3; done >> /run/cur.log
