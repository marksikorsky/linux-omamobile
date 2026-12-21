/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Pixel 9 Pro XL boot display, 1344x2992, one RGB plane, two DSC encoders.
 * Register definitions and ordering: Google display/samsung cal_9865,
 * android-gs-caimito-6.1-android16, regs-decon.h, regs-dsim.h,
 * decon_reg.c and dsim_reg.c. Addresses are from Komodo's device tree.
 * No access to panel commands, FIFOs, security controls or test patterns.
 */
#include <linux/iopoll.h>

#define KM_DSIM		0x19440000
#define KM_PHY		0x19460000
#define KM_SYS		0x19420000
#define KM_WIN		0x19480000
#define KM_SUB		0x19490000
#define KM_WINCON	0x194a0000
#define KM_MIPI_CON	0x1008
#define KM_PHY_ISO	0x3eb8
#define KM_PLL_EN	BIT(12)
#define KM_CLK_SEL	BIT(26)
#define KM_CLK_HS	BIT(20)
#define KM_LANES	GENMASK(4, 0)
#define KM_CMD_ON	(BIT(8) | BIT(1) | BIT(0))
#define KM_UPDATE	(BIT(31) | BIT(20) | GENMASK(13, 0))

static const u16 km_main_regs[] = {
	/* SRAM selection, trigger, blender, output FIFO, urgent thresholds. */
	0x300, 0x304, 0x308, 0x30c, 0x310, 0x320, 0x324, 0x328, 0x32c, 0x330,
	0x030, 0x034, 0x040, 0x044, 0x068, 0x200, 0x204, 0x220, 0x224, 0x228,
	0x240, 0x250, 0x280, 0x284, 0x290, 0x294, 0x298, 0x29c, 0x2a0,
	0x2c0, 0x2c4, 0x2c8, 0x2cc,
	0x2d0, 0x2d4, 0x2e0, 0x2e4, 0x410, 0x440,
};

static const u16 km_dsc_regs[] = {
	/* CONTROL0, CONTROL1, CONTROL3 and the picture parameter set. */
	0x00, 0x04, 0x0c, 0x40, 0x44, 0x48, 0x4c, 0x50, 0x54, 0x58, 0x5c,
	0x60, 0x64, 0x68, 0x6c, 0x70, 0x74, 0x78, 0x7c, 0x80, 0x84, 0x88,
	0x8c, 0x90, 0x94, 0x98, 0x9c, 0xa4,
};
static const u16 km_out_regs[] = { 0x8000, 0x8004, 0x8008, 0x800c };
static const u16 km_win_regs[] = { 0x04, 0x08, 0x0c, 0x10, 0x14, 0x18, 0x1c };
static const u16 km_dsim_regs[] = {
	0x24, 0x28, 0x2c, 0x30, 0x34, 0x38, 0x3c, 0x74, 0x78,
	0x7c, 0x80, 0x84, 0x88, 0x4c, 0x54,
};
static const u16 km_phy_regs[] = {
	/* Shared bias then PLL controls, with PLL enable handled separately. */
	0x00, 0x04, 0x08, 0x0c, 0x10, 0x14,
	0x104, 0x108, 0x10c, 0x110, 0x114, 0x118, 0x11c, 0x120, 0x124,
};
static const u16 km_lane_regs[] = {
	0x04, 0x08, 0x0c, 0x10, 0x14, 0x30, 0x34, 0x38, 0x3c, 0x40, 0x44,
};

static struct {
	void __iomem *dc, *dsi, *phy, *sys, *win, *sub, *wincon;
	u32 global, irq, extra, clk, config, sfr, pll, rst, win_id, win_en;
	u32 lane[5], timing[5][ARRAY_SIZE(km_lane_regs)];
	u32 main[ARRAY_SIZE(km_main_regs)], dsc[2][ARRAY_SIZE(km_dsc_regs)];
	u32 output[ARRAY_SIZE(km_out_regs)], window[ARRAY_SIZE(km_win_regs)];
	u32 link[ARRAY_SIZE(km_dsim_regs)], analog[ARRAY_SIZE(km_phy_regs)];
} km;

static int km_display_map(void)
{
	km.dc = zuma_map(KOMODO_DECON);
	km.dsi = zuma_map(KM_DSIM);
	km.phy = zuma_map(KM_PHY);
	km.sys = zuma_map(KM_SYS);
	km.win = zuma_map(KM_WIN);
	km.sub = zuma_map(KM_SUB);
	km.wincon = zuma_map(KM_WINCON);
	return km.dc && km.dsi && km.phy && km.sys && km.win &&
	       km.sub && km.wincon ? 0 : -ENOMEM;
}

static void km_copy(void __iomem *base, const u16 *offsets, u32 *data,
		    unsigned int n, bool restore)
{
	unsigned int i;

	for (i = 0; i < n; i++) {
		if (restore)
			writel(data[i], base + offsets[i]);
		else
			data[i] = readl(base + offsets[i]);
	}
}

#define KM_COPY(base, name, data, restore) \
	km_copy(base, km_##name##_regs, data, ARRAY_SIZE(km_##name##_regs), restore)

static void km_controller(bool restore)
{
	unsigned int i;

	KM_COPY(km.dc, main, km.main, restore);
	for (i = 0; i < 2; i++)
		KM_COPY(km.sub + i * 0x1000, dsc, km.dsc[i], restore);
	KM_COPY(km.sub, out, km.output, restore);
	KM_COPY(km.win + km.win_id * 0x1000, win, km.window, restore);
}

static int km_display_save(void)
{
	unsigned int i, active = 0;

	km.global = readl(km.dc + 0x20);
	km.irq = readl(km.dc + 0x60);
	km.extra = readl(km.dc + 0x64);
	if ((km.global & KM_CMD_ON) != KM_CMD_ON)
		return -EINVAL;
	for (i = 0; i < 14; i++) {
		u32 en = readl(km.wincon + i * 0x1000);

		if (en & BIT(0)) {
			km.win_en = en;
			km.win_id = i;
			active++;
		}
	}
	if (active != 1 || (km.win_en & GENMASK(7, 4))) {
		pr_warn("zuma-sleep: expected a single DPP0 window, got %u\n", active);
		return -EINVAL;
	}
	km_controller(false);
	km.clk = readl(km.dsi + 0x20);
	km.config = readl(km.dsi + 0x4c);
	km.sfr = readl(km.dsi + 0x64);
	km.rst = readl(km.sys + KM_MIPI_CON);
	if ((km.config & KM_LANES) != KM_LANES ||
	    !(readl(pmu + KM_PHY_ISO) & BIT(0)))
		return -EHOSTDOWN;
	KM_COPY(km.dsi, dsim, km.link, false);
	km.pll = readl(km.phy + 0x100);
	KM_COPY(km.phy, phy, km.analog, false);
	for (i = 0; i < ARRAY_SIZE(km.lane); i++) {
		void __iomem *lane = km.phy + 0x300 + 0x100 * i;

		km.lane[i] = readl(lane) & ~BIT(1);
		KM_COPY(lane, lane, km.timing[i], false);
	}
	pr_info("zuma-sleep: window %u, DECON %#x, DSIM %#x, PLL %#x, reset %#x\n",
		km.win_id, km.global, km.config, km.pll, km.rst);
	return 0;
}

/* Select oscillator, release the PLL and lanes, then select the word clock. */
static int km_link_restore(void)
{
	void __iomem *sys = km.sys + KM_MIPI_CON;
	u32 v, clk = km.clk & ~(KM_CLK_SEL | KM_CLK_HS);
	unsigned int i;

	if (!(readl(pmu + KM_PHY_ISO) & BIT(0))) {
		zuma_pmu_write(KM_PHY_ISO, readl(pmu + KM_PHY_ISO) | BIT(0));
		if (!(readl(pmu + KM_PHY_ISO) & BIT(0)))
			return -EACCES;
	}
	if (readl(km.dsi + 0x4c) == km.config &&
	    (readl(km.phy + 0x140) & BIT(0)))
		return 0;

	writel(readl(sys) & ~BIT(4), sys);
	writel(0, km.dsi + 0x20);
	writel(BIT(0), km.dsi + 4);
	if (readl_poll_timeout_atomic(km.dsi + 4, v, !(v & BIT(0)), 2, 2000))
		return -ETIMEDOUT;
	writel(KM_LANES, km.dsi + 0x4c);
	writel(clk, km.dsi + 0x20);
	writel(readl(sys) & ~BIT(0), sys);
	if (!(readl(km.phy + 0x140) & BIT(0))) {
		writel(km.pll & ~KM_PLL_EN, km.phy + 0x100);
		KM_COPY(km.phy, phy, km.analog, true);
		for (i = 0; i < ARRAY_SIZE(km.lane); i++) {
			void __iomem *lane = km.phy + 0x300 + 0x100 * i;

			writel(km.lane[i] & ~BIT(0), lane);
			KM_COPY(lane, lane, km.timing[i], true);
		}
		writel(km.pll | KM_PLL_EN, km.phy + 0x100);
		if (readl_poll_timeout_atomic(km.phy + 0x140, v, v & BIT(0), 2, 3000))
			return -ENOLCK;
	}
	for (i = 0; i < ARRAY_SIZE(km.lane); i++) {
		void __iomem *lane = km.phy + 0x300 + 0x100 * i;

		writel(km.lane[i] | BIT(0), lane);
		if (readl_poll_timeout_atomic(lane, v, v & BIT(1), 2, 2000))
			return -ETIME;
	}
	writel(readl(sys) | BIT(0), sys);
	writel(km.clk & ~KM_CLK_HS, km.dsi + 0x20);
	/* Compression mode latches only with shadow writes enabled. */
	writel(km.sfr | BIT(1) | BIT(0), km.dsi + 0x64);
	KM_COPY(km.dsi, dsim, km.link, true);
	writel(km.sfr, km.dsi + 0x64);
	writel(km.clk, km.dsi + 0x20);
	return 0;
}

static int km_display_restore(void)
{
	u32 global = readl(km.dc + 0x20);
	int ret;

	pr_info("zuma-sleep: wake DECON %#x DSIM %#x reset %#x\n",
		global, readl(km.dsi + 0x4c), readl(km.sys + KM_MIPI_CON));
	if ((global & KM_CMD_ON) == KM_CMD_ON)
		return 0;
	ret = km_link_restore();
	if (ret)
		return ret;
	writel(km.global & (BIT(20) | BIT(8)), km.dc + 0x20);
	km_controller(true);
	writel(km.win_en, km.wincon + km.win_id * 0x1000);
	writel(km.extra, km.dc + 0x64);
	writel(km.irq, km.dc + 0x60);
	writel(km.global & (BIT(20) | KM_CMD_ON), km.dc + 0x20);
	writel(KM_UPDATE, km.dc + 0x50);
	pr_info("zuma-sleep: display restarted, DECON %#x DSIM %#x PHY %#x\n",
		readl(km.dc + 0x20), readl(km.dsi + 0x4c), readl(km.dsi + 0x1c));
	return 0;
}
