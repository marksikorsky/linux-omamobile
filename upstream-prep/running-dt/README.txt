What the phone boots in slot B (vendor_kernel_boot_b, image sha256 59fc8d0c8c9b88b6...), 2026-12-21

Slot-B DTB = komodo-tcpc/vkb/tcpc-pd.dts. It was NOT made by merging overlays (no fdtoverlay
script or log exists): the DTB unpacked from the previous vendor_kernel_boot (un/dtb, decompiled
= base.dts, identical) was hand-edited and recompiled with dtc (warnings: dtc.log):
  base.dts -> tcpc.dts     tcpc@25: label komodo_tcpc, compatible "maxim,max77779-tcpc",
                           status okay, connector: self-powered, op-sink-microwatt 2600000,
                           sink-pdos 5V/3A; power-supplies = <&komodo_tcpc>
                           (image 9f76a541..., komodo-tcpc/vkb/img)
  tcpc.dts -> tcpc-pd.dts  sink-pdos += 9V/2.2A and PPS 5-21V/3A (same content as komodo-pd9v/pd9v.dtso)
                           (image 59fc8d0c..., in slot B)
decompiled/komodo-tcpc__vkb__tcpc-pd.dtb.dts is a fresh dtc -I dtb of the built DTB; it differs from
tcpc-pd.dts only in number formatting and phandle resolution.
The cs40l26 and HSI2C9 nodes present in base.dts come from the base DTB (komodo board file), not
from these edits.

Runtime overlays (applied by small trial modules via of_overlay_fdt_apply, not in the DTB):
  komodo-tcpc/komodo_tcpc_ov.c + tcpc.dtso, komodo-pd9v/komodo_pd_ov.c + pd9v.dtso,
  komodo-up/ov/komodo_bat_ov.c + bat.dtso
Other overlays kept for reference (trials; decompiled/ holds dtc output of each .dtbo):
  motor cs40l26 + hsi2c9, bat10 hsi2c10, nfc2 (+ live dtso), ln8411, f2 fingerprint, front camera,
  images/komodo-board.dtbo
komodo-tcpc/chg2/: max77779 charger sources (max77779_charger.c current, .ilim.c variant, wt.c).
Identifier grep (MAC, IMEI, serial, SSID, emails, IPs, paths): no hits; bootargs has no serial.
