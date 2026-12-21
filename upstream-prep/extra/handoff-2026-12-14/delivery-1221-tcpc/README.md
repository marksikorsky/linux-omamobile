# USB-C on Komodo: MAX77779 TCPC and charger input limit (21 Dec)

**Cause of "USB lost after re-plug".** The USB-C port controller at 4-0025 is a MAX77779
TCPC (VID 0x0456, PID 0x7779), not the MAX77759 named in our DT, and its node was disabled.
Its USB data switch (reg 0x93, TCPC_VENDOR_USBSW_CTRL) is 0x09 when the bootloader hands over;
a detach clears it to 0 (0x24 during BC1.2) and with no TCPC driver nobody set it back.
dwc3 then sits in link Suspend; soft_connect and a dwc3 rebind do not help; writing 0x09 does.

**Live trial (no flashing).** `komodo_tcpc_ov.ko` applies `tcpc.dtso` to the running tree
(OF_OVERLAY): tcpci_maxim binds as max77779-tcpc, typec port0 + partner, PD contract with a Mac
5 V 3 A, sink/device; on re-plug the driver restored 0x09 within 1 s.
(Unloading the trial modules prints devm/power_supply WARNs: trial-only teardown paths.)

**Charger input limit.** After TCPC init the chip's CHGIN_ILIM went back to its 500 mA reset.
[0001](0001-max77779-charger-input-limit-from-tcpm.patch): input_current_limit follows the
supplier's (TCPM) current_max up to 3 A, is writable 0.1-3 A, and the 10 s poll restores it after
a chip re-detection. CHG_CNFG_09 is not behind CHGPROT. Verified live: 3 A at probe, 1 A by hand,
5 A rejected, simulated reset to 500 mA restored.

**Image.** vendor_kernel_boot 9f76a541 = images-k0-battery (34320daa) with only the DT changes in
[vkb-dtb.diff](vkb-dtb.diff) (pack.py rebuilds 34320daa bit for bit from the old DTB).
On the phone: /var/lib/k-tcpc-20261221/{vendor_kernel_boot.img,vkb-before.img}; patched charger
module in /lib/modules/$(uname -r)/updates/. Kernel stays #11.
Build dir: ~/komodo-work/build/komodo-tcpc.

**Flashed (21 Dec, 01:02 phone time).** vendor_kernel_boot_b (sda26) = 9f76a541, on Mark's approval.
First boot: tcpc@25 is maxim,max77779-tcpc, bound to maxtcpc; typec port0 + partner, device/sink,
usb_power_delivery; TCPM current_max 3 A, charger input_current_limit 3 A (patched module from
updates/); USB gadget configured, switch 0x09; no failed units. The userspace crutch
([userspace-crutch](userspace-crutch)) was disabled and moved to /var/lib/omamobile-backup-20261221.
Rollback: `dd if=/var/lib/k-tcpc-20261221/vkb-before.img of=/dev/sda26 bs=1M conv=fsync`, and remove
/lib/modules/$(uname -r)/updates/max77779_charger.ko + depmod -a.
