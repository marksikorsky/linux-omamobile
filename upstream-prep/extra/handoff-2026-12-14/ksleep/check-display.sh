#!/bin/bash
# A short visual check for the user session on Komodo. Leaves the panel blanked.
set -eu
S=/sys/bus/platform/drivers/gs-decon/19470000.display-controller/stats
dpms() {
    su phoneuser -c "XDG_RUNTIME_DIR=/run/user/1000 hyprctl -i 0 dispatch 'hl.dsp.dpms({ action = \"$1\" })'"
}
field() { awk -v key="$1" '$1==key {print $2}' "$S"; }
[[ $(cat /sys/class/drm/card*-*/dpms) == Off ]] || exit 1
echo 1 >/sys/module/gs_decon/parameters/screen_off
t0=$(field flip_timeouts)
trap 'dpms disable' EXIT
dpms enable
sleep 0.6
[[ $(cat /sys/class/drm/card*-*/dpms) == On ]]
f0=$(field frame_done)
c0=$(field frame_count)
e0=$(field hw_te_cnt)
sleep 1
f1=$(field frame_done)
c1=$(field frame_count)
e1=$(field hw_te_cnt)
dpms disable
trap - EXIT
sleep 0.6
t1=$(field flip_timeouts)
f2=$(field frame_done)
sleep 0.25
f3=$(field frame_done)
echo "frames/s=$(( (c1-c0) & 0xffffffff )) frame_done/s=$((f1-f0)) TE/s=$(( (e1-e0) & 65535 )) missed=$((t1-t0)) frames while blanked=$((f3-f2))"
[[ $(field trigger_masked) == 1 && $(cat /sys/class/drm/card*-*/dpms) == Off ]]
(( f1 - f0 >= 50 && t0 == t1 && f2 == f3 ))
