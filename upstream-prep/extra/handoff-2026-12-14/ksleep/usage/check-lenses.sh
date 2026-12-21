#!/bin/bash
# Three raw frames per camera to verify streaming. No file sink or preview.
set -euo pipefail
cd /var/lib/k1214/usage
exec 8>/run/komodo-blank.lock
exec 9>/run/zuma-test.lock
flock -n 8
flock -n 9
[[ $(cat /sys/class/drm/card*-*/dpms) == Off && ! -e /sys/module/zuma_sleep ]]
id=$(od -An -tx1 -j16 -N20 /sys/module/ak7375/notes/.note.gnu.build-id |tr -d '[:space:]')
[[ "$id" == e27dbe9447d9c1cf150d999733718860c2b1597b ]]
echo "AK7375 $id"
health() {
    ../phone_idle.py > /dev/null
    python3 -B - <<'PY'
import lens_recheck as l
l.u.cameras_idle()
for dev in ("0-000f","3-000c"):
    status=l.snapshot(dev)
    print(dev, "idle VDD/VIO", status)
    assert status==[0,0]
PY
}
health
for camera in 1 2; do
    [[ $(cat /sys/class/drm/card*-*/dpms) == Off ]]
    echo "camera $camera"
    addr=1c040000
    if [[ $camera == 2 ]]; then addr=1c050000; fi
    start=$(date +%s)
    runuser -u phoneuser -- env XDG_RUNTIME_DIR=/run/user/1000 timeout 18 cam -c "$camera" --capture=3 -s role=raw 2>&1 |awk '/fps|frames captured/{n++} END {print "frame reports", n+0; exit n!=3}'
    sleep .9
    line=$(journalctl -b -k --since "@$start" -o cat --no-pager |grep "$addr.csis: stopped:"|tail -1)
    echo "$line"
    [[ $line == *"link errors 0 "*"WDMA done 3 errors 0 "*"missed frame ends 0"* ]]
    health
done
