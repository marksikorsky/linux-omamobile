// SPDX-License-Identifier: GPL-2.0-only
/* Temporary bring-up tool. Use with gs-decon blanked and only on Komodo. */
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_panel.h>
#include "km4_resume.h"

static unsigned int op;
module_param(op, uint, 0400);
MODULE_PARM_DESC(op, "0 read status, 2 panel off, 3 panel wake");

/* Observe only documented, powered registers on a running boot display. */
static void km4_status(void)
{
	void __iomem *pmu = ioremap(0x15460000, SZ_64K);
	void __iomem *dc, *dsi, *dma, *dpp, *sub;

	if (!pmu)
		return;
	if (!(readl(pmu + 0x1d04) & 1) || !(readl(pmu + 0x1d84) & 1)) {
		iounmap(pmu);
		return;
	}
	iounmap(pmu);
	dc = ioremap(0x19470000, SZ_4K);
	dsi = ioremap(0x19440000, SZ_4K);
	dma = ioremap(0x19900000, SZ_4K);
	dpp = ioremap(0x19930000, SZ_4K);
	sub = ioremap(0x19490000, SZ_64K);
	if (!dc || !dsi || !dma || !dpp || !sub)
		goto out;
	pr_info("km4-check: DECON global %x trig %x req %x irq %x extra %x path %x/%x %x of %x/%x/%x/%x split %x/%x\n",
		readl(dc + 0x20), readl(dc + 0x30), readl(dc + 0x50), readl(dc + 0x70),
		readl(dc + 0x74), readl(dc + 0x200), readl(dc + 0xa00), readl(dc + 0x204),
		readl(dc + 0x290), readl(dc + 0x294), readl(dc + 0x298), readl(dc + 0x2b0),
		readl(dc + 0x280), readl(dc + 0x284));
	pr_info("km4-check: DSIM link %x/%x clk %x phy %x int %x ctrl %x fifo %x underrun %x cfg %x cmp %x/%x if %x dsc %x/%x\n",
		readl(dsi + 8), readl(dsi + 0xc), readl(dsi + 0x20), readl(dsi + 0x1c),
		readl(dsi + 0x50), readl(dsi + 0x64), readl(dsi + 0x68), readl(dsi + 0x34),
		readl(dsi + 0x4c), readl(dsi + 0x74), readl(dsi + 0x78), readl(sub + 0x8000),
		readl(sub), readl(sub + 0x1000));
	pr_info("km4-check: transfer %x threshold %x resol %x cmd %x TE %x/%x PPS %x/%x/%x/%x\n",
		readl(dsi + 0x30), readl(dsi + 0x38), readl(dsi + 0x3c), readl(dsi + 0x80),
		readl(dsi + 0x84), readl(dsi + 0x88), readl(sub + 0x40), readl(sub + 0x44),
		readl(sub + 0x48), readl(sub + 0x4c));
	pr_info("km4-check: DMA en %x irq %x err %x in %x DPP irq %x err %x op %x size %x\n",
		readl(dma), readl(dma + 4), readl(dma + 0x740), readl(dma + 8),
		readl(dpp + 0x18), readl(dpp + 0x1c), readl(dpp + 0x30), readl(dpp + 0x3c));
out:
	iounmap(sub);
	iounmap(dpp);
	iounmap(dma);
	iounmap(dsi);
	iounmap(dc);
}

static int __init km4_check_init(void)
{
	struct mipi_dsi_device *dsi;
	struct device_node *np;
	struct drm_panel *panel;
	u8 mode = 0;
	int ret;

	if (!of_machine_is_compatible("google,zumapro-komodo") || op > 3 || op == 1)
		return -ENODEV;
	np = of_find_compatible_node(NULL, NULL, "google,km4");
	if (!np)
		return -ENODEV;
	dsi = of_find_mipi_dsi_device_by_node(np);
	panel = of_drm_find_panel(np);
	of_node_put(np);
	if (!dsi) {
		if (!IS_ERR_OR_NULL(panel))
			drm_panel_put(panel);
		return -ENODEV;
	}
	if (IS_ERR_OR_NULL(panel)) {
		ret = -ENODEV;
		goto done;
	}
	if (!op)
		km4_status();
	if (op == 2) {
		drm_panel_disable(panel);
		drm_panel_unprepare(panel);
		ret = panel->prepared ? -EIO : 0;
		goto done;
	}
	if (op == 3) {
		ret = km4_start(panel, dsi);
		if (ret)
			goto done;
		msleep(35);
	}
	ret = mipi_dsi_dcs_get_power_mode(dsi, &mode);
done:
	pr_info("km4-check: op %u power %#x result %d\n", op, mode, ret);
	if (!IS_ERR_OR_NULL(panel))
		drm_panel_put(panel);
	put_device(&dsi->dev);
	return ret;
}
module_init(km4_check_init);

static void __exit km4_check_exit(void)
{
}
module_exit(km4_check_exit);
MODULE_DESCRIPTION("Komodo KM4 bring-up check");
MODULE_LICENSE("GPL");
