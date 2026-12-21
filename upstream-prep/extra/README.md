# Komodo (Pixel 9 Pro XL): work that was in no git repository (2026-12-21)

Staged for review before it goes into a repository. Nothing here is a Google
binary; vendor firmware, factory images and per-device calibration are left out.
Identifiers were checked for (MACs, IMEI/IMSI/ICCID, serials, SSIDs/PSKs,
personal e-mail, LAN IPs); the phone's local user and host names were replaced
with "phoneuser" / "komodo". Derek Ross's address stays in a dt-binding patch
header (upstream maintainer line).

| Path | Came from | What it is |
|---|---|---|
| handoff-2026-12-14/ksleep/ | Mac: ~/Desktop/pixel-linux/handoff-2026-12-14/ksleep (no .ko/.o/images, files over 2 MB dropped) | Out-of-tree sleep and power modules and their tools: zuma_sleep (+ cp2 RTC/MMIO trials), km4 panel resume, komodo_rails, komodo_meter, komodo_amps, usage/komodo_mif (memory DVFS) and komodo_c2, .build/panel/komodo_scan.c, .build/disp copies of gs-decon/km4/dsim with the idle changes, ACPM queue tests; measurement scripts and results |
| handoff-2026-12-14/camera-tele, camera-tele-power | Mac handoff | Telephoto IMX858 (5x): PERIC0 USI1 clocks, hsi2c1/csis2 DT, power sequence |
| handoff-2026-12-14/camera-front | Mac handoff | Front IMX858 binding and DT (CSIS6) |
| handoff-2026-12-14/haptics, delivery-1216/motor-boot/*.dtso | Mac handoff | CS40L26A on HSI2C9 at 0x43: bus and client DT overlays used for the running DT |
| handoff-2026-12-14/nfc | Mac handoff | ST54L/NFC notes and DT draft (not yet working) |
| handoff-2026-12-14/delivery-1221-tcpc | Mac handoff | MAX77779 TCPC: DT diff that went into vendor_kernel_boot_b, the first charger input-limit patch, trial overlay loader, the retired userspace USB-data workaround |
| handoff-2026-12-14/*.md | Mac handoff | CAMERA-IMX858, HAPTICS, NFC write-ups |
| phone/etc/systemd/system/komodo-*.service/.timer | phone, hand-made | komodo-mif (memory DVFS module + adaptive service), komodo-panel-auto/-bind (panel scan module, 60 Hz handoff), komodo-sensor-power, komodo-boot-success (marks slot B successful) |
| phone/etc/systemd/system/omamobile-sit*.service.d/93-komodo-*.conf | phone | Drop-ins that run the local modem overlays below instead of the packaged ones |
| phone/var/lib/k1214/{data064,ims063}/*.py | phone | Those local modem-sit overlays (roaming data bearer, IMS trial) |
| phone/etc/systemd/system.conf.d/10-komodo-watchdog.conf | phone | systemd hardware watchdog settings |
| phone/etc/NetworkManager/conf.d/zz-komodo-wifi-powersave.conf | phone | Wi-Fi power save on wlp1s0 |
| phone/etc/udev/rules.d/20-omamobile-torch.rules | phone | Torch brightness for the video group |
| phone/usr/local/libexec/komodo-mif, komodo-panel | phone | Built komodo_mif.ko and komodo_scan.ko (7.3.0-rc6-omamobile-komodo+ #11) plus their scripts |

Not here (elsewhere already): the kernel trees and the #11 working-tree snapshot
(bundles in marksikorsky/linux-omamobile claude/project-thread-e9z32x-backup and
~/komodo-work/backup-2026-12-21), the slot-B device tree.
