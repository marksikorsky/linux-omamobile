/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Komodo DTBO 34 fragments 27-29, Tensor G4, kernel #8.
 * The vendor pinctrl syscore hook restores the pins before exynos-pm
 * releases pad retention. Here pinctrl runs in device resume_early,
 * after both TOP_OUT and CPIF's noirq resume. Restore the eight output
 * fields at syscore time. Leave CPIF's handshake, reset and IRQs alone.
 */
#include <linux/clk.h>

#ifdef KOMODO_CP_TRIAL
static bool cp_trial;
module_param(cp_trial, bool, 0400);
#ifdef KOMODO_CP_RTC_TRIAL
MODULE_PARM_DESC(cp_trial, "Supervised S5400 trial, core guard unless rtc_owner matches");
static unsigned int rtc_owner;
module_param(rtc_owner, uint, 0400);
MODULE_PARM_DESC(rtc_owner, "PID of the one-shot RTC supervisor, 15s from load");
static unsigned long km_rtc_until;
#else
MODULE_PARM_DESC(cp_trial, "One S5400 core test only, requests wake before firmware entry");
#endif
#else
static const bool cp_trial;
#endif

#define KM_CP_BYPASS		0x3ec4
#define KM_CP_HSI1		0x2b04
#define KM_CP_DAT		0x04
#define KM_CP_PUD		0x08
#define KM_CP_DRV		0x0c
#define KM_CP_PDN		0x10
#define KM_CP_PULL_PDN		0x14
#define KM_CP_WAKE_MASK		(BIT(19) | BIT(20))
#define KM_CP_ACTIVE		(BIT(0) | BIT(2) | BIT(3))
#define KM_CP_PULL_ERROR	BIT(4)
#define KM_CP_PDN_ERROR		BIT(5)
#define KM_CP_FINISH_CLK_ERROR	BIT(7)
#define KM_CP_INPUT_ERROR	BIT(10)
#define KM_CP_WAKE_ERROR	BIT(11)

static struct km_gpio {
	const char *path;
	phys_addr_t pa;
	struct clk *clk;
	void __iomem *base;
} km_gpio[] = {
	{ "/soc/pinctrl@154e0000", 0x154e0000 }, /* FAR_ALIVE, gpa5 */
	{ "/soc/pinctrl@154d0000", 0x154d0000 }, /* ALIVE, gpa7 */
	{ "/soc/pinctrl@10840000", 0x10840000 }, /* PERIC0 */
	{ "/soc/pinctrl@10c40000", 0x10c40000 }, /* PERIC1 */
};

static struct km_output {
	u16 group, offset;
	u32 pins, high, fields, pdn_fields;
	u32 con, dat, pud, drv, pdn, pull;
} km_outputs[] = {
	{ 2, 0x100, BIT(3), BIT(3) },			/* gpp8 */
	{ 2, 0x180, GENMASK(3, 2), GENMASK(3, 2) },	/* gpp12 */
	{ 2, 0x220, GENMASK(3, 0), BIT(3) },		/* gpp16, AP_ACTIVE low */
	{ 3, 0x040, BIT(6), BIT(6) },			/* gpp21 */
};

static struct {
	u32 start, wake, ready, released, final;
	u32 lost, errors, before, after, core_guard;
} km_trace;

/*
 * Kernel #8 checks pm_wakeup_pending() between syscore_suspend() and
 * suspend_ops->enter(). Force that path even if someone clears pm_test.
 * This also skips the test delay and makes the state write return -EBUSY.
 * Do not cancel the wake request. The next freeze clears it normally.
 */
static void km_cp_core_guard(void)
{
	if (pm_wakeup_pending())
		km_trace.errors |= KM_CP_WAKE_ERROR;
#ifdef KOMODO_CP_RTC_TRIAL
	/* Only the RTC build can proceed. A missed deadline or a partial
	 * power transition must take the normal guarded early return. */
	if (rtc_owner > 1 && rtc_owner == current->tgid &&
	    time_before(jiffies, km_rtc_until) && deadman_s == 180 &&
	    !km_trace.errors && !zuma_stats.smc_errors && !zuma_stats.wait_errors &&
	    !zuma_stats.cycle_refused && !zuma_stats.cycle_stuck &&
	    zuma_stats.cycle_down == 0x7ffcf && zuma_nr_gate_saved == 40 &&
	    s2mpu && wakeup2_int_en == 0x1f0) {
		km_trace.core_guard = 2;
		return;
	}
#endif
	pm_system_wakeup();
	km_trace.core_guard = 1;
}

static void km_cp_put(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_gpio); i++) {
		struct km_gpio *g = &km_gpio[i];

		if (g->clk) {
			clk_unprepare(g->clk);
			clk_put(g->clk);
			g->clk = NULL;
		}
	}
}

static int km_cp_init(void)
{
	unsigned int i, j;

	if (!komodo_cpif || !READ_ONCE(komodo_cpif->driver) || !keep_display)
		return -ENODEV;
#ifdef KOMODO_CP_RTC_TRIAL
	km_rtc_until = jiffies + 15 * HZ;
#endif
	for (i = 0; i < ARRAY_SIZE(km_gpio); i++) {
		struct km_gpio *g = &km_gpio[i];
		struct device_node *np;
		struct clk *clk;
		int ret;

		g->base = zuma_map(g->pa);
		if (!g->base)
			return -ENOMEM;
		np = of_find_node_by_path(g->path);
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
		g->clk = clk;
	}
	for (i = 0; i < ARRAY_SIZE(km_outputs); i++) {
		struct km_output *b = &km_outputs[i];

		for (j = 0; j < 8; j++) {
			if (b->pins & BIT(j)) {
				b->fields |= 15U << (4 * j);
				b->pdn_fields |= 3U << (2 * j);
			}
		}
	}
	return 0;
}

static void km_cp_disable(unsigned int count)
{
	while (count)
		clk_disable(km_gpio[--count].clk);
}

static int km_cp_enable(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(km_gpio); i++) {
		if (clk_enable(km_gpio[i].clk)) {
			km_cp_disable(i);
			return -EIO;
		}
	}
	return 0;
}

/* Bit 0 PS_HOLD, 1 WAKEUP, 2 PHONE_ACTIVE, 3 CP_WRST_N. */
static u32 km_cp_inputs(void)
{
	u32 v = readl(km_gpio[0].base + KM_CP_DAT) & 7;

	return v | (readl(km_gpio[1].base + 0xc0 + KM_CP_DAT) & BIT(3));
}

/* WAKEUP can change during resume. The other three inputs must stay high. */
static u32 km_cp_resume_inputs(void)
{
	u32 v = km_cp_inputs();

	if ((v & KM_CP_ACTIVE) != KM_CP_ACTIVE)
		km_trace.errors |= KM_CP_INPUT_ERROR;
	return v;
}

static bool km_cp_field(void __iomem *reg, u32 mask, u32 value)
{
	u32 old = readl(reg);

	if (!((old ^ value) & mask))
		return true;
	writel((old & ~mask) | (value & mask), reg);
	return !((readl(reg) ^ value) & mask);
}

static void km_cp_undo(unsigned int count)
{
	while (count) {
		struct km_output *b = &km_outputs[--count];
		void __iomem *p = km_gpio[b->group].base + b->offset;

		if (!km_cp_field(p + KM_CP_PULL_PDN, b->fields, b->pull))
			km_trace.errors |= KM_CP_PULL_ERROR;
		if (!km_cp_field(p + KM_CP_PDN, b->pdn_fields, b->pdn))
			km_trace.errors |= KM_CP_PDN_ERROR;
	}
}

static int km_cp_enter(void)
{
	unsigned int i;
	int ret = -EBUSY;

	/* Only one cycle per load. Keep the result even on success. */
	if (km_trace.errors || km_trace.core_guard)
		return -EIO;
	if (!READ_ONCE(komodo_cpif->driver) || !keep_display ||
	    sleep_hint != ZUMA_CPU_INFORM_SLEEP_HSI1ON || !flexpmu ||
	    pd_cycle != 0x7ffcf || s2mpu_nr != ARRAY_SIZE(zuma_s2mpus) ||
	    wakeup_int_en != 0x180bf || !(readl(pmu + KM_CP_HSI1) & 1) ||
	    !(readl(pmu + KM_CP_BYPASS) & 1) ||
	    (readl(pmu + ZUMA_EINT_WAKEUP_MASK(1)) & KM_CP_WAKE_MASK))
		return -EBUSY;
	if (km_cp_enable())
		return -EIO;
	memset(&km_trace, 0, sizeof(km_trace));
	km_trace.start = km_cp_inputs();
	if (km_trace.start != KM_CP_ACTIVE)
		goto out;

	/* Validate every pin before touching any sleep settings. */
	for (i = 0; i < ARRAY_SIZE(km_outputs); i++) {
		struct km_output *b = &km_outputs[i];
		void __iomem *p = km_gpio[b->group].base + b->offset;

		b->con = readl(p);
		b->dat = readl(p + KM_CP_DAT);
		if ((b->con & b->fields) != (0x11111111 & b->fields) ||
		    (b->dat & b->pins) != b->high)
			goto out;
		b->pud = readl(p + KM_CP_PUD);
		b->drv = readl(p + KM_CP_DRV);
		b->pdn = readl(p + KM_CP_PDN);
		b->pull = readl(p + KM_CP_PULL_PDN);
	}
	for (i = 0; i < ARRAY_SIZE(km_outputs); i++) {
		struct km_output *b = &km_outputs[i];
		void __iomem *p = km_gpio[b->group].base + b->offset;

		if (!km_cp_field(p + KM_CP_PDN, b->pdn_fields, b->pdn_fields) ||
		    !km_cp_field(p + KM_CP_PULL_PDN, b->fields, 0)) {
			km_cp_undo(i + 1);
			ret = -EIO;
			goto out;
		}
	}
	if (km_cp_inputs() != km_trace.start)
		km_cp_undo(ARRAY_SIZE(km_outputs));
	else
		ret = 0;
out:
	km_cp_disable(ARRAY_SIZE(km_gpio));
	return ret;
}

/* Called before any TOP_OUT bit is set, including on a core test. */
static void km_cp_restore(void)
{
	unsigned int i;

	if (km_cp_enable()) {
		km_trace.errors |= BIT(6);
		return;
	}
	km_trace.wake = km_cp_resume_inputs();
	km_trace.before = readl(pmu + ZUMA_TOP_OUT);
	for (i = 0; i < ARRAY_SIZE(km_outputs); i++) {
		struct km_output *b = &km_outputs[i];
		void __iomem *p = km_gpio[b->group].base + b->offset;

		if (((readl(p) ^ b->con) & b->fields) ||
		    ((readl(p + KM_CP_DAT) ^ b->dat) & b->pins))
			km_trace.lost |= BIT(i);
		/* Set the output latch first, then re-select GPIO output. */
		if ((readl(p) ^ b->con) & b->fields) {
			u32 dat = readl(p + KM_CP_DAT);

			/* Input readback need not match the output latch. */
			writel((dat & ~b->pins) | (b->dat & b->pins), p + KM_CP_DAT);
		} else if (!km_cp_field(p + KM_CP_DAT, b->pins, b->dat)) {
			km_trace.errors |= BIT(0);
		}
		if (!km_cp_field(p + KM_CP_PUD, b->fields, b->pud))
			km_trace.errors |= BIT(1);
		if (!km_cp_field(p + KM_CP_DRV, b->fields, b->drv))
			km_trace.errors |= BIT(2);
		if (!km_cp_field(p, b->fields, b->con))
			km_trace.errors |= BIT(3);
		if ((readl(p + KM_CP_DAT) ^ b->dat) & b->pins)
			km_trace.errors |= BIT(0);
	}
	km_trace.ready = km_cp_resume_inputs();
	km_cp_disable(ARRAY_SIZE(km_gpio));
}

static void km_cp_finish(bool released)
{
	if (km_cp_enable()) {
		km_trace.errors |= KM_CP_FINISH_CLK_ERROR;
		return;
	}
	if (released) {
		km_trace.released = km_cp_resume_inputs();
		km_trace.after = readl(pmu + ZUMA_TOP_OUT);
		km_cp_undo(ARRAY_SIZE(km_outputs));
	} else {
		/* Retry a missed or partial rollback once. Keep the error latched. */
		if (km_trace.errors & (KM_CP_FINISH_CLK_ERROR | KM_CP_PULL_ERROR |
				       KM_CP_PDN_ERROR))
			km_cp_undo(ARRAY_SIZE(km_outputs));
		km_trace.final = km_cp_resume_inputs();
		if (!(readl(pmu + KM_CP_HSI1) & 1))
			km_trace.errors |= BIT(8);
		/* Match the one-time PHY init only if its bypass was lost. */
		if (!(readl(pmu + KM_CP_BYPASS) & 1)) {
			zuma_pmu_write(KM_CP_BYPASS, readl(pmu + KM_CP_BYPASS) | 1);
			if (!(readl(pmu + KM_CP_BYPASS) & 1))
				km_trace.errors |= BIT(9);
		}
	}
	km_cp_disable(ARRAY_SIZE(km_gpio));
}

static void km_cp_report(struct seq_file *m)
{
	seq_printf(m, "cp2-core: guard %u smc errors %u\n",
		   km_trace.core_guard, zuma_stats.smc_errors);
	seq_printf(m, "cp2: in %#x wake %#x ready %#x released %#x final %#x lost %#x errors %#x top %#x -> %#x\n",
		   km_trace.start, km_trace.wake, km_trace.ready,
		   km_trace.released, km_trace.final, km_trace.lost,
		   km_trace.errors, km_trace.before, km_trace.after);
}
