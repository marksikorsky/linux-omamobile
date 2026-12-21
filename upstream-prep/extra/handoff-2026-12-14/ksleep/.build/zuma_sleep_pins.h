/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Samsung restore writes CON before DAT. If a bank has lost state, an
 * active-low reset can briefly be asserted. Prime only latches of known
 * Komodo outputs which were high before sleep and are still inputs.
 * Layout: pinctrl-exynos-arm64.c, zumapro_pin_{peric0,peric1,hsi1}.
 */
#include <linux/clk.h>

static struct km_bank {
	const char *path;
	struct clk *clk;
	void __iomem *base;
	u32 pa;
} km_banks[] = {
	{ .path = "/soc/pinctrl@10840000", .pa = 0x10840000 },
	{ .path = "/soc/pinctrl@10c40000", .pa = 0x10c40000 },
	{ .path = "/soc/pinctrl@12040000", .pa = 0x12040000 },
};

static struct km_pin {
	u8 bank, offset, pin;
	bool high;
} km_pins[] = {
	{ 0, 0x00, 0 }, /* KM4 reset */
	{ 0, 0x20, 1 }, /* touchscreen reset */
	{ 0, 0xc0, 3 }, /* top amp reset */
	{ 1, 0x40, 5 }, /* display VDDD enable */
	{ 2, 0x40, 1 }, /* bottom amp reset */
};

static void km_clocks_put(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_banks); i++) {
		struct km_bank *b = &km_banks[i];

		if (b->clk) {
			clk_unprepare(b->clk);
			clk_put(b->clk);
			b->clk = NULL;
		}
	}
}

static int km_clocks_get(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_banks); i++) {
		struct km_bank *b = &km_banks[i];
		struct device_node *np;
		struct clk *clk;
		int ret;

		b->base = zuma_map(b->pa);
		if (!b->base)
			return -ENOMEM;
		np = of_find_node_by_path(b->path);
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
		b->clk = clk;
	}
	return 0;
}

static int km_latches(bool restore)
{
	unsigned int i;
	u32 outputs = 0, high = 0, primed = 0;

	if (!(readl(pmu + 0x2b04) & BIT(0)))
		return -EHOSTDOWN;
	for (i = 0; i < ARRAY_SIZE(km_pins); i++) {
		struct km_pin *pin = &km_pins[i];
		struct km_bank *b = &km_banks[pin->bank];
		void __iomem *reg = b->base + pin->offset;
		u32 fn, dat;
		int ret;

		ret = clk_enable(b->clk);
		if (ret)
			return ret;
		fn = (readl(reg) >> (pin->pin * 4)) & 15;
		dat = readl(reg + 4);
		if (fn == 1)
			outputs |= BIT(i);
		if (dat & BIT(pin->pin))
			high |= BIT(i);
		if (!restore) {
			pin->high = !!(outputs & high & BIT(i));
		} else if (pin->high && !fn) {
			writel(dat | BIT(pin->pin), reg + 4);
			readl(reg + 4);
			primed |= BIT(i);
		}
		clk_disable(b->clk);
	}
	pr_info("zuma-sleep: pins %s output %#x high %#x primed %#x\n",
		restore ? "wake" : "save", outputs, high, primed);
	return 0;
}
