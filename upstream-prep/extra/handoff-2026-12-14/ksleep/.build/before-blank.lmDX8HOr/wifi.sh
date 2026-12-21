#!/bin/bash
# wifi.sh off|on|wait [SECONDS]: the Wi-Fi chip and its PCIe port, taken down and up as a whole
D=/sys/bus/platform/drivers/gs201-pcie; N=13120000.pcie
case $1 in
off) [ -e $D/$N ] && echo $N > $D/unbind ;;
on)  [ -e $D/$N ] || echo $N > $D/bind ;;
wait) gw=$(ip route 2>/dev/null | awk "/^default.*wlp/ {print \$3; exit}"); gw=${gw:-<router-ip>}
      for i in $(seq ${2:-60}); do ping -c1 -W1 $gw >/dev/null 2>&1 && { echo "up after ${i}s"; exit 0; }; sleep 1; done
      echo "no network after ${2:-60}s"; exit 1 ;;
esac
