#!/usr/bin/env python3
"""Test the kernel functions selected by the Komodo DT, entirely in host memory."""
from pathlib import Path
import subprocess
import sys

out = Path(sys.argv[1]).resolve()
clk = (out/'clk-exynos-clkout.c').read_text()
i2c = (out/'i2c.c').read_text()
core = (out/'core.c').read_text()


def cut(text, start, end):
    i = text.index(start)
    return text[i:text.index(end,i)]


(out/'pad.inc').write_text(
    cut(clk,'#define ZUMAPRO_PAD_CTRL_NFC_CLK','/* A pad') +
    cut(clk,'struct exynos_clkout_pad_desc {','module_param(gs101') +
    cut(clk,'static bool exynos_clkout_pad_active_low(', 'struct exynos_clkout {') +
    cut(clk,'static const struct exynos_clkout_pad_desc exynos_clkout_zumapro_pads[]','static_assert(ARRAY_SIZE(exynos_clkout_zumapro') +
    cut(clk,'static int exynos_clkout_pad_enable(', 'static const struct clk_ops exynos_clkout_pad_ops'))
(out/'phy.inc').write_text(cut(i2c,'#define NXP_NCI_I2C_DRIVER_NAME','static int nxp_nci_i2c_write('))
(out/'bus.inc').write_text(cut(i2c,'static int nxp_nci_i2c_probe(', 'static const struct i2c_device_id'))
(out/'nci.inc').write_text(
    cut(core,'static int nxp_nci_open(', 'static int nxp_nci_send(') +
    cut(core,'#define ST54L_NCI_PROP_NFC_MODE_SET','static const struct nci_driver_ops nxp_nci_prop_ops') +
    cut(core,'static int nxp_nci_post_setup(', 'static const struct nci_ops nxp_nci_ops') +
    cut(core,'int nxp_nci_probe(', 'EXPORT_SYMBOL(nxp_nci_probe)') +
    cut(core,'void nxp_nci_remove(', 'EXPORT_SYMBOL(nxp_nci_remove)'))
src = Path(__file__).with_name('test-nfc.c')
for title,flags in [('host', []),('ASan+UBSan',['-fsanitize=address,undefined','-fno-sanitize-recover=all'])]:
    print(title,flush=True)
    binary = out/'test-nfc'
    subprocess.run(['cc','-std=c11','-O1','-Wall','-Wextra','-Werror',*flags,
                    '-I',str(out),str(src),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
