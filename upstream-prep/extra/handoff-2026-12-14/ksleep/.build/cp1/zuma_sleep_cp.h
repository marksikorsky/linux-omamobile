/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Komodo S5400 outputs. DTBO 34, fragments 28 and 29 use PDN_PREV
 * with no pull while the pads are retained. The stock active mux, CPIF
 * handshake and the PCIe sleep checks stay under their drivers' control.
 * Bank layout: drivers/pinctrl/samsung/pinctrl-exynos-arm64.c.
 */
#include <linux/clk.h>

static bool keep_cp;
module_param(keep_cp, bool, 0444);
MODULE_PARM_DESC(keep_cp, "Retain Komodo AP-to-CP lines during deep sleep");

#define KM_CP_BYPASS	0x3ec4
#define KM_CP_CON	0x00
#define KM_CP_DAT	0x04
#define KM_CP_PDN	0x10
#define KM_CP_PULL_PDN	0x14

static struct km_peric {
	const char *path;
	struct clk *clk;
	void __iomem *base;
	u32 pa;
} km_perics[] = {
	{ .path = "/soc/pinctrl@10840000", .pa = 0x10840000 },
	{ .path = "/soc/pinctrl@10c40000", .pa = 0x10c40000 },
};

static struct km_cp_bank {
	u8 bank;
	u16 offset;
	u32 pins, sleep_high;
	u32 con_mask, pdn_mask, old_pdn, old_pull;
} km_cp_banks[] = {
	{ 0, 0x100, BIT(3), BIT(3) }, /* gpp8 */
	{ 0, 0x180, GENMASK(3, 2), GENMASK(3, 2) }, /* gpp12 */
	{ 0, 0x220, GENMASK(3, 0), BIT(3) }, /* gpp16, AP_ACTIVE must be low */
	{ 1, 0x040, BIT(6), BIT(6) }, /* gpp21 */
};

static void km_cp_put(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_perics); i++) {
		struct km_peric *p = &km_perics[i];

		if (p->clk) {
			clk_unprepare(p->clk);
			clk_put(p->clk);
			p->clk = NULL;
		}
	}
}

static int km_cp_init(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_perics); i++) {
		struct km_peric *p = &km_perics[i];
		struct device_node *np;
		struct clk *clk;
		int ret;

		p->base = zuma_map(p->pa);
		if (!p->base)
			return -ENOMEM;
		np = of_find_node_by_path(p->path);
		if (!np)
			return -ENODEV;
		clk = of_clk_get_by_name(np, "pclk");
		of_node_put(np);
		if (IS_ERR(clk))
			return PTR_ERR(clk);
		ret = clk_prepare(clk);
		if (ret) {
			clk_put(clk);
			return ret;
		}
		p->clk = clk;
	}
	return 0;
}

static void km_cp_update(void __iomem *reg, u32 mask, u32 val)
{
	writel((readl(reg) & ~mask) | (val & mask), reg);
}

static int km_cp_pads(bool resume)
{
	unsigned int i, j, enabled = 0, changed = 0;
	int ret = 0;

	if (!(readl(pmu + 0x2b04) & 1))
		return -EHOSTDOWN;
	if (!(readl(pmu + KM_CP_BYPASS) & BIT(0))) {
		/* phy-zuma-pcie releases isolation only on the first init. */
		if (!resume)
			return -EHOSTDOWN;
		zuma_pmu_write(KM_CP_BYPASS, readl(pmu + KM_CP_BYPASS) | BIT(0));
		if (!(readl(pmu + KM_CP_BYPASS) & BIT(0)))
			ret = -EIO;
	}

	for (i = 0; i < ARRAY_SIZE(km_perics); i++) {
		if (clk_enable(km_perics[i].clk)) {
			ret = -EIO;
			goto out;
		}
		enabled++;
	}
	if (!resume) {
		/* Check all eight signals before changing any sleep setting. */
		for (i = 0; i < ARRAY_SIZE(km_cp_banks); i++) {
			struct km_cp_bank *b = &km_cp_banks[i];
			void __iomem *r = km_perics[b->bank].base + b->offset;

			for (j = 0; j < 8; j++) {
				if (b->pins & BIT(j)) {
					b->con_mask |= 15U << (4 * j);
					b->pdn_mask |= 3U << (2 * j);
				}
			}
			if ((readl(r + KM_CP_CON) & b->con_mask) !=
			    (0x11111111 & b->con_mask) ||
			    (readl(r + KM_CP_DAT) & b->pins) != b->sleep_high) {
				pr_info("zuma-sleep: CP not idle at bank %u\n", i);
				ret = -EBUSY;
				goto out;
			}
			b->old_pdn = readl(r + KM_CP_PDN);
			b->old_pull = readl(r + KM_CP_PULL_PDN);
		}
	}
	for (i = 0; i < ARRAY_SIZE(km_cp_banks); i++) {
		struct km_cp_bank *b = &km_cp_banks[i];
		void __iomem *r = km_perics[b->bank].base + b->offset;

		if (resume) {
			/* On context loss, preload DAT before restoring output mode. */
			if (!(readl(r + KM_CP_CON) & b->con_mask)) {
				km_cp_update(r + KM_CP_DAT, b->pins, b->sleep_high);
				km_cp_update(r + KM_CP_CON, b->con_mask, 0x11111111);
			}
			continue;
		}
		km_cp_update(r + KM_CP_PDN, b->pdn_mask, b->pdn_mask);
		km_cp_update(r + KM_CP_PULL_PDN, b->con_mask, 0);
		changed++;
		if ((readl(r + KM_CP_PDN) & b->pdn_mask) != b->pdn_mask ||
		    (readl(r + KM_CP_PULL_PDN) & b->con_mask)) {
			ret = -EIO;
			break;
		}
	}
	if (resume || ret) {
		for (i = 0; i < (resume ? ARRAY_SIZE(km_cp_banks) : changed); i++) {
			struct km_cp_bank *b = &km_cp_banks[i];
			void __iomem *r = km_perics[b->bank].base + b->offset;

			km_cp_update(r + KM_CP_PDN, b->pdn_mask, b->old_pdn);
			km_cp_update(r + KM_CP_PULL_PDN, b->con_mask, b->old_pull);
		}
	}
out:
	while (enabled)
		clk_disable(km_perics[--enabled].clk);
	pr_info("zuma-sleep: CP pads %s rc %d\n", resume ? "resume" : "retain", ret);
	return ret;
}
