// SPDX-License-Identifier: GPL-2.0-only
/* Host test for the lab module. Only ordinary memory and fake clocks. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint32_t u32;
typedef uint16_t u16;
typedef uintptr_t phys_addr_t;
#define __iomem
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BIT(i) (1U << (i))
#define GENMASK(h, l) ((BIT((h) + 1) - 1) & ~(BIT(l) - 1))
#define READ_ONCE(x) (x)
#define module_param(a, b, c)
#define MODULE_PARM_DESC(a, b)
#define IS_ERR(p) ((p) == NULL)
#define PTR_ERR(p) (-ENODEV)
#define ZUMA_CPU_INFORM_SLEEP_HSI1ON 6
#define ZUMA_TOP_OUT 0x3920
#define ZUMA_EINT_WAKEUP_MASK(n) (0x3a80 + 4 * (n))

static bool keep_display = true, flexpmu = true;
static u32 sleep_hint = 6, pd_cycle = 0x7ffcf, s2mpu_nr = 13, wakeup_int_en = 0x180bf;
extern const u32 zuma_s2mpus[13];
static struct { bool driver; } cpif = { true }, *komodo_cpif = &cpif;
static struct clk { int enabled, prepared; } clocks[4];
static struct device_node { int id; } node;
static u32 banks[4][0x400 / 4], regs[0x4000 / 4];
static void *pmu = regs;
static int bad_clock, cases, failures;
static void *dropped, *flip_after;
static struct { void *addr; u32 changed; } writes[128];
static unsigned int nwrites;
static int pending;
static bool pm_wakeup_pending(void) { return pending > 0; }
static void pm_system_wakeup(void) { pending++; }

static void *zuma_map(phys_addr_t pa)
{
	const u32 ids[] = { 0x154e0000, 0x154d0000, 0x10840000, 0x10c40000 };
	for (unsigned int i = 0; i < ARRAY_SIZE(ids); i++)
		if (ids[i] == pa) {
			node.id = i;
			return banks[i];
		}
	return NULL;
}
static struct device_node *of_find_node_by_path(const char *path)
{
	return path ? &node : NULL;
}
static struct clk *of_clk_get_by_name(struct device_node *n, const char *name)
{
	assert(!strcmp(name, "pclk"));
	return &clocks[n->id];
}
#define of_node_put(n) ((void)(n))
#define clk_put(c) ((void)(c))
static int clk_prepare(struct clk *c) { assert(!c->prepared++); return 0; }
static void clk_unprepare(struct clk *c) { assert(c->prepared-- == 1); }
static int clk_enable(struct clk *c)
{
	assert(c->prepared && !c->enabled);
	if (c - clocks == bad_clock)
		return -EIO;
	c->enabled++;
	return 0;
}
static void clk_disable(struct clk *c) { assert(c->enabled-- == 1); }
static u32 readl(void *p) { return *(u32 *)p; }
static void writel(u32 val, void *p)
{
	assert(nwrites < ARRAY_SIZE(writes));
	writes[nwrites].addr = p;
	writes[nwrites++].changed = readl(p) ^ val;
	if (p == dropped) {
		dropped = NULL;
		return;
	}
	*(u32 *)p = val;
	if (p == flip_after) {
		banks[0][1] ^= BIT(1);
		flip_after = NULL;
	}
}
static void zuma_pmu_write(u32 off, u32 val) { writel(val, pmu + off); }
struct seq_file;
#define seq_printf(m, ...) ((void)(m))
#ifdef KOMODO_CP_RTC_TRIAL
#define HZ 250
#define time_before(a,b) ((long)((a)-(b)) < 0)
static struct { unsigned tgid; } task = { 1234 }, *current = &task;
static unsigned long jiffies;
static bool s2mpu = true;
static unsigned deadman_s = 180, wakeup2_int_en = 0x1f0, zuma_nr_gate_saved = 40;
static struct { u32 smc_errors, wait_errors, cycle_refused, cycle_stuck, cycle_down; }
	zuma_stats = { .cycle_down = 0x7ffcf };
#endif

#include "../zuma_sleep_cp.h"

/* Independent expected masks from DTBO 34 and zumapro_pin_peric{0,1}. */
static const struct {
	u32 *reg, pins, high, fields, pdn;
} outputs[] = {
	{ &banks[2][0x100 / 4], 0x08, 0x08, 0x0000f000, 0x00c0 },
	{ &banks[2][0x180 / 4], 0x0c, 0x0c, 0x0000ff00, 0x00f0 },
	{ &banks[2][0x220 / 4], 0x0f, 0x08, 0x0000ffff, 0x00ff },
	{ &banks[3][0x040 / 4], 0x40, 0x40, 0x0f000000, 0x3000 },
};
static u32 saved[4][0x400 / 4];

static void inputs(u32 v)
{
	banks[0][1] = v & 7;
	banks[1][0xc4 / 4] = v & 8;
}
static void reset(void)
{
	cases++;
	bad_clock = -1;
	dropped = flip_after = NULL;
	nwrites = 0;
	memset(&km_trace, 0, sizeof(km_trace));
	memset(regs, 0, sizeof(regs));
	memset(banks, 0xa5, sizeof(banks));
	inputs(0xd);
	regs[0x2b04 / 4] = regs[0x3ec4 / 4] = 1;
	for (unsigned int i = 0; i < ARRAY_SIZE(outputs); i++) {
		u32 *p = outputs[i].reg;
		p[0] = (p[0] & ~outputs[i].fields) | (0x11111111 & outputs[i].fields);
		p[1] = (p[1] & ~outputs[i].pins) | outputs[i].high;
		p[4] &= ~outputs[i].pdn;
		p[5] |= outputs[i].fields;
	}
	memcpy(saved, banks, sizeof(saved));
}
static void check_writes(void)
{
	for (unsigned int i = 0; i < ARRAY_SIZE(clocks); i++)
		assert(!clocks[i].enabled);
	for (unsigned int w = 0; w < nwrites; w++) {
		u32 mask = 0;
		for (unsigned int i = 0; i < ARRAY_SIZE(outputs); i++)
			for (unsigned int j = 0; j < 6; j++)
				if (writes[w].addr == outputs[i].reg + j)
					mask = j == 1 ? outputs[i].pins :
					       j == 4 ? outputs[i].pdn : outputs[i].fields;
		assert(mask && !(writes[w].changed & ~mask));
	}
}
#define CHECK(expr) do { if (!(expr)) { \
	fprintf(stderr, "case %d (line %d) failed: %s\n", cases, __LINE__, #expr); \
	failures++; } } while (0)
static void refused(void)
{
	assert(km_cp_enter() == -EBUSY && !nwrites);
	check_writes();
}
static void preflight(void)
{
	for (u32 v = 0; v < 16; v++) {
		if (v == 0xd)
			continue;
		reset();
		inputs(v);
		refused();
	}
	reset(); cpif.driver = false; refused(); cpif.driver = true;
	reset(); sleep_hint = 4; refused(); sleep_hint = 6;
	reset(); s2mpu_nr--; refused(); s2mpu_nr++;
	reset(); pd_cycle = 7; refused(); pd_cycle = 0x7ffcf;
	reset(); wakeup_int_en = 0x1f0bf; refused(); wakeup_int_en = 0x180bf;
	reset(); regs[0x2b04 / 4] = 0; refused();
	reset(); regs[0x3ec4 / 4] = 0; refused();
	reset(); regs[0x3a84 / 4] = BIT(19); refused();
	reset(); regs[0x3a84 / 4] = BIT(20); refused();
	for (int i = 0; i < 4; i++) {
		reset(); bad_clock = i;
		assert(km_cp_enter() == -EIO && !nwrites);
		check_writes();
		reset(); outputs[i].reg[0] ^= outputs[i].fields; refused();
		reset(); outputs[i].reg[1] ^= outputs[i].pins; refused();
		for (int j = 4; j <= 5; j++) {
			reset(); dropped = outputs[i].reg + j;
			assert(km_cp_enter() == -EIO && !dropped);
			assert(!memcmp(saved, banks, sizeof(saved)));
			check_writes();
		}
	}
	reset(); flip_after = outputs[3].reg + 5;
	assert(km_cp_enter() == -EBUSY && !flip_after);
	inputs(0xd);
	assert(!memcmp(saved, banks, sizeof(saved)));
	check_writes();
}
static void cycle(u32 wake, bool lost, bool clock_failure)
{
	reset();
	assert(!km_cp_enter());
	assert(nwrites == 8);
	for (unsigned int i = 0; i < ARRAY_SIZE(outputs); i++) {
		u32 *p = outputs[i].reg;
		assert((p[4] & outputs[i].pdn) == outputs[i].pdn);
		assert(!(p[5] & outputs[i].fields));
		if (lost) {
			p[0] &= ~outputs[i].fields;
			p[1] &= ~outputs[i].pins;
			p[2] ^= outputs[i].fields;
			p[3] ^= outputs[i].fields;
		}
	}
	inputs(wake);
	km_cp_restore();
	assert(km_trace.lost == (lost ? 15U : 0U));
	if (lost)
		for (unsigned int i = 0; i < ARRAY_SIZE(outputs); i++) {
			assert(writes[8 + 4*i].addr == outputs[i].reg + 1);
			assert(writes[8 + 4*i + 3].addr == outputs[i].reg);
		}
	regs[ZUMA_TOP_OUT / 4] = 0x7a80;
	if (clock_failure)
		bad_clock = 2;
	km_cp_finish(true);
	bad_clock = -1;
	km_cp_finish(false);
	assert(km_trace.wake == wake && km_trace.ready == wake && km_trace.final == wake);
	if (!clock_failure)
		assert(km_trace.released == wake && km_trace.before == 0 && km_trace.after == 0x7a80);
	inputs(0xd);
	CHECK(!memcmp(saved, banks, sizeof(saved)));
	check_writes();
	if (clock_failure || (wake & 0xd) != 0xd) {
		unsigned int count = nwrites;
		CHECK(km_trace.errors != 0);
		CHECK(km_cp_enter() == -EIO && nwrites == count);
	} else {
		assert(!km_trace.errors);
	}
}

static void rollback_faults(void)
{
	for (unsigned int i = 0; i < ARRAY_SIZE(outputs); i++) {
		for (int j = 4; j <= 5; j++) {
			reset();
			assert(!km_cp_enter());
			km_cp_restore();
			dropped = outputs[i].reg + j;
			km_cp_finish(true);
			assert(!dropped && km_trace.errors == BIT(j == 4 ? 5 : 4));
			assert(memcmp(saved, banks, sizeof(saved)));
			km_cp_finish(false);
			assert(!memcmp(saved, banks, sizeof(saved)));
			assert(km_cp_enter() == -EIO);
			check_writes();
		}
	}
}

static void transient_inputs(void)
{
	for (int stage = 0; stage < 3; stage++) {
		reset();
		assert(!km_cp_enter());
		inputs(stage == 0 ? 0x9 : 0xf);
		km_cp_restore();
		inputs(stage == 1 ? 0xc : 0xd);
		km_cp_finish(true);
		inputs(stage == 2 ? 0x5 : 0xd);
		km_cp_finish(false);
		inputs(0xd);
		assert(km_trace.errors == BIT(10));
		assert(km_cp_enter() == -EIO);
		assert(!memcmp(saved, banks, sizeof(saved)));
		check_writes();
	}
}

static void core_guard(void)
{
	for (int external = 0; external <= 1; external++) {
		reset();
		assert(!km_cp_enter());
		pending = external;
		km_cp_core_guard();
		assert(pending == external + 1 && km_trace.core_guard);
		assert(km_trace.errors == (external ? BIT(11) : 0));
		km_cp_restore();
		km_cp_finish(true);
		km_cp_finish(false);
		assert(!memcmp(saved, banks, sizeof(saved)));
		pending = 0;
		assert(km_cp_enter() == -EIO);
		check_writes();
	}
}

#ifdef KOMODO_CP_RTC_TRIAL
static void rtc_guard(void)
{
	unsigned *guards[] = { &rtc_owner, &task.tgid, &deadman_s, &wakeup2_int_en,
		&zuma_nr_gate_saved, &zuma_stats.smc_errors, &zuma_stats.wait_errors,
		&zuma_stats.cycle_refused, &zuma_stats.cycle_stuck, &zuma_stats.cycle_down };
	rtc_owner = task.tgid;
	for (int i = -4; i < (int)ARRAY_SIZE(guards); i++) {
		reset();
		assert(!km_cp_enter());
		if (i >= 0) *guards[i] ^= 1;
		s2mpu = i != -3;
		pending = i == -2;
		jiffies = km_rtc_until - (i != -1);
		km_cp_core_guard();
		assert(km_trace.core_guard == (i == -4 ? 2U : 1U));
		assert(pending == (i != -4) + (i == -2));
		km_cp_restore();
		km_cp_finish(true);
		km_cp_finish(false);
		assert(!memcmp(saved, banks, sizeof(saved)));
		assert(km_cp_enter() == -EIO);
		if (i >= 0) *guards[i] ^= 1;
		check_writes();
	}
}
#endif

int main(void)
{
	assert(!cp_trial);
	cp_trial = true;
	assert(!km_cp_init());
	preflight();
	cycle(0xd, false, false);
	cycle(0xf, true, false);
	cycle(0xd, true, true);
	cycle(0x8, true, false);
	cycle(0x9, false, false);
	cycle(0xc, false, false);
	cycle(0x5, false, false);
	rollback_faults();
	transient_inputs();
	core_guard();
#ifdef KOMODO_CP_RTC_TRIAL
	rtc_guard();
#endif
	km_cp_report(NULL);
	km_cp_put();
	for (unsigned int i = 0; i < ARRAY_SIZE(clocks); i++)
		assert(!clocks[i].enabled && !clocks[i].prepared);
	printf("cp2 MMIO: %d cases, %d failed checks\n", cases, failures);
	return failures != 0;
}
