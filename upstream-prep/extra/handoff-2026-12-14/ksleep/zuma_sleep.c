// SPDX-License-Identifier: GPL-2.0-only
/*
 * Tensor G3/G4 (zuma, zumapro) system sleep.
 *
 * The firmware enters and leaves system sleep by itself once the boot CPU
 * powers down in PSCI SYSTEM_SUSPEND, but only if the kernel has told it
 * so: each CPU leaves a hint in its PMU CPU_INFORM register saying how deep
 * its power-down goes, and around the call the kernel programs the wake-up
 * sources, saves the clock controllers that lose their state and runs the
 * SoC's enter and exit sequences. This is what Google's exynos-pm, exynos-cpupm
 * and cal-if modules do; the sequences are theirs.
 */

#include <linux/arm-smccc.h>
#include <linux/bits.h>
#include <linux/cpu.h>
#include <linux/cpuhotplug.h>
#include <linux/cpumask.h>
#include <linux/debugfs.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/reboot.h>
#include <linux/seq_file.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/suspend.h>
#include <linux/syscore_ops.h>
#include <linux/uaccess.h>
#include <linux/workqueue.h>
#include <media/v4l2-dev.h>
#include <media/videobuf2-core.h>

#define ZUMA_PMU_BASE			0x15460000
#define ZUMA_SMC_PRIV_REG		0x82000504
#define ZUMA_PRIV_REG_WRITE		1

#define ZUMA_CPU_INFORM(cpu)		(0x0860 + 4 * (cpu))
#define ZUMA_CPU_INFORM_C1		0
#define ZUMA_CPU_INFORM_C2		1
#define ZUMA_CPU_INFORM_CPD		2
#define ZUMA_CPU_INFORM_SLEEP		4
#define ZUMA_CPU_INFORM_SLEEP_HSI1ON	6

#define ZUMA_SMC_PREPARE_PD_ONOFF	0x82000410
#define ZUMA_PD_DOWN			0
#define ZUMA_TZPC_GROUP			2
#define ZUMA_CMU_CONTROLLER_OPTION	0x0800

/* a clock gate: under the kernel's hand, and passing the clock */
#define ZUMA_GATE_MANUAL		BIT(20)
#define ZUMA_GATE_CG_VAL		BIT(21)
#define ZUMA_GATE_AUTO			BIT(28)

#define ZUMA_TOP_OUT			0x3920
#define ZUMA_WAKEUP_INT_EN		0x3944
#define ZUMA_WAKEUP_STAT		0x3950
#define ZUMA_WAKEUP2_INT_EN		0x3964
#define ZUMA_WAKEUP2_STAT		0x3970
#define ZUMA_EINT_WAKEUP_MASK(n)	(0x3a80 + 4 * (n))

/* the power management firmware's memory, and its debug buffer in there */
#define ZUMA_APM_SRAM			0x15700000
#define ZUMA_APM_SRAM_SIZE		0x58000
#define ZUMA_APM_INITDATA		0xa000
#define FLEXPMU_LINE(id)		(16 * (id) + 8)
#define FLEXPMU_SW_FLAG			10
#define FLEXPMU_MIF_ALWAYS_ON		21
#define FLEXPMU_AP_COUNT_SLEEP		22
#define FLEXPMU_LINES			43
#define FLEXPMU_MIF_COUNT_SLEEP		23

enum pmucal_seq_acctype {
	PMUCAL_READ = 0,
	PMUCAL_WRITE,
	PMUCAL_COND_READ,
	PMUCAL_COND_WRITE,
	PMUCAL_SAVE_RESTORE,
	PMUCAL_COND_SAVE_RESTORE,
	PMUCAL_WAIT,
	PMUCAL_WAIT_TWO,
	PMUCAL_CHECK_SKIP,
	PMUCAL_COND_CHECK_SKIP,
	PMUCAL_WRITE_WAIT,
	PMUCAL_WRITE_RETRY,
	PMUCAL_WRITE_RETRY_INV,
	PMUCAL_WRITE_RETURN,
	PMUCAL_SET_BIT_ATOMIC,
	PMUCAL_CLR_BIT_ATOMIC,
	PMUCAL_DELAY,
	PMUCAL_CLEAR_PEND,
};

struct pmucal_seq {
	u32 access_type;
	const char *sfr_name;
	phys_addr_t base_pa;
	void __iomem *base_va;
	u32 offset;
	u32 mask;
	u32 value;
	phys_addr_t cond_base_pa;
	void __iomem *cond_base_va;
	u32 cond_offset;
	u32 cond_mask;
	u32 cond_value;
	bool need_restore;
};

#define PMUCAL_SEQ_DESC(_type, _name, _base, _offset, _mask, _value,	\
			_cond_base, _cond_offset, _cond_mask, _cond_value) { \
	.access_type = _type,						\
	.sfr_name = _name,						\
	.base_pa = _base,						\
	.offset = _offset,						\
	.mask = _mask,							\
	.value = _value,						\
	.cond_base_pa = _cond_base,					\
	.cond_offset = _cond_offset,					\
	.cond_mask = _cond_mask,					\
	.cond_value = _cond_value,					\
}

#include "zuma_sleep_tables.h"
#include "zuma_sleep_pd.h"

/* Keep a device reference. CPIF can be bound after this module loads. */
static struct device *komodo_cpif;
static struct device *komodo_csis[2];
#define KOMODO_ISPFE BIT(17)
static bool enable = true;
module_param(enable, bool, 0644);
MODULE_PARM_DESC(enable, "Prepare the SoC for system sleep when suspending to RAM (default=1)");

/* Google's device tree: RTC alarms and ticks, EINTs, PCIe and USB wake-up */
static unsigned int wakeup_int_en = 0x1f0bf;
module_param(wakeup_int_en, uint, 0644);
MODULE_PARM_DESC(wakeup_int_en, "PMU WAKEUP_INT_EN while asleep");

/* the firmware's and the audio processor's mailboxes */
static unsigned int wakeup2_int_en = 0x1f0;
module_param(wakeup2_int_en, uint, 0644);
MODULE_PARM_DESC(wakeup2_int_en, "PMU WAKEUP2_INT_EN while asleep");

static unsigned int sleep_hint = ZUMA_CPU_INFORM_SLEEP;
module_param(sleep_hint, uint, 0644);
MODULE_PARM_DESC(sleep_hint, "Bring-up: the boot CPU's hint for system sleep: 4 sleep, 6 sleep with the HSI1 block left on (default=4)");

static unsigned int watch_delay_ms = 2000;
module_param(watch_delay_ms, uint, 0644);
MODULE_PARM_DESC(watch_delay_ms, "Bring-up: how long after a resume the watched registers are read again (default=2000)");

static bool watch_late = true;
module_param(watch_late, bool, 0644);
MODULE_PARM_DESC(watch_late, "Bring-up: read the registers added to the watch list from now on a third time after the resume (default=Y)");

static unsigned int deadman_s;
module_param(deadman_s, uint, 0644);
MODULE_PARM_DESC(deadman_s, "Bring-up: restart the system this many seconds after a resume from sleep unless debugfs zuma_sleep/alive is written (default=0, off)");

static void __iomem *pmu;
static void __iomem *apm_sram, *flexpmu;

static struct {
	phys_addr_t pa;
	void __iomem *va;
} zuma_maps[112];
static unsigned int zuma_nr_maps;


#include "zuma_sleep_gates.h"

static bool s2mpu = true;
module_param(s2mpu, bool, 0644);

MODULE_PARM_DESC(s2mpu, "Take the stage 2 memory protection off again after the sleep (default=Y)");

static bool gates = true;
module_param(gates, bool, 0644);
MODULE_PARM_DESC(gates, "Hand the clock gates back to the clock controllers for the sleep (default=1)");

static struct {
	void __iomem *reg;
	phys_addr_t cmu;
	u32 val;
} zuma_gate_saved[512];
static unsigned int zuma_nr_gate_saved;

/* bring-up: registers to compare across a sleep */
static struct {
	phys_addr_t pa;
	void __iomem *reg;
	u32 before, wake, after;
	bool late;
} zuma_watch[1536];
static unsigned int zuma_nr_watch;

static bool zuma_armed;
static int zuma_cpuhp = -1;
static struct dentry *zuma_dir;

static struct {
	unsigned int suspends, sleeps, early;
	u32 apsoc_before, apsoc_after;
	u32 mif_before, mif_after;
	u32 sw_flag[2];
	u32 wait_errors, wait_error_offset;
	u32 cycle_down, cycle_stuck, cycle_up, cycle_refused;
	u32 plane_restored;
	u32 mif_always_on;
	u32 wakeup_stat, wakeup2_stat;
	u32 eint_mask[3];
	unsigned int gates;
	unsigned int s2mpus;
	u32 s2mpu_mask;
	unsigned int smc_errors;
	u32 smc_error_offset;
	u32 top_out[3];
} zuma_stats;

static void zuma_pmu_write(u32 offset, u32 val)
{
	struct arm_smccc_res res;

	arm_smccc_smc(ZUMA_SMC_PRIV_REG, ZUMA_PMU_BASE + offset,
		      ZUMA_PRIV_REG_WRITE, val, 0, 0, 0, 0, &res);
	if (res.a0) {
		zuma_stats.smc_errors++;
		zuma_stats.smc_error_offset = offset;
	}
}

static void __iomem *zuma_map(phys_addr_t pa)
{
	unsigned int i;

	for (i = 0; i < zuma_nr_maps; i++)
		if (zuma_maps[i].pa == pa)
			return zuma_maps[i].va;

	if (zuma_nr_maps == ARRAY_SIZE(zuma_maps))
		return NULL;

	zuma_maps[i].va = ioremap(pa, SZ_64K);
	if (!zuma_maps[i].va)
		return NULL;
	zuma_maps[i].pa = pa;
	zuma_nr_maps++;

	return zuma_maps[i].va;
}

static int zuma_map_seq(struct pmucal_seq *seq, unsigned int n)
{
	unsigned int i;

	for (i = 0; i < n; i++) {
		if (seq[i].base_pa) {
			seq[i].base_va = zuma_map(seq[i].base_pa);
			if (!seq[i].base_va)
				return -ENOMEM;
		}
		if (seq[i].cond_base_pa) {
			seq[i].cond_base_va = zuma_map(seq[i].cond_base_pa);
			if (!seq[i].cond_base_va)
				return -ENOMEM;
		}
	}

	return 0;
}

/* PMU registers are written by the firmware, everything else directly */
static void zuma_seq_writel(const struct pmucal_seq *s, u32 offset, u32 val)
{
	if (s->base_pa == ZUMA_PMU_BASE)
		zuma_pmu_write(offset, val);
	else
		writel(val, s->base_va + offset);
}

static void zuma_seq_write(const struct pmucal_seq *s)
{
	u32 val = s->value;

	if (s->mask != U32_MAX)
		val = (readl(s->base_va + s->offset) & ~s->mask) |
		      (s->value & s->mask);

	zuma_seq_writel(s, s->offset, val);
}

static bool zuma_seq_cond(const struct pmucal_seq *s)
{
	return (readl(s->cond_base_va + s->cond_offset) & s->cond_mask) ==
	       s->cond_value;
}

static void zuma_seq_run(struct pmucal_seq *seq, unsigned int n)
{
	unsigned int i;
	bool skip = false;

	for (i = 0; i < n; i++) {
		struct pmucal_seq *s = &seq[i];

		if (skip) {
			skip = false;
			continue;
		}

		switch (s->access_type) {
		case PMUCAL_CHECK_SKIP:
			skip = (readl(s->base_va + s->offset) & s->mask) ==
			       s->value;
			break;
		case PMUCAL_COND_WRITE:
			if (!zuma_seq_cond(s))
				break;
			fallthrough;
		case PMUCAL_WRITE:
			zuma_seq_write(s);
			break;
		case PMUCAL_CLEAR_PEND:
			zuma_seq_writel(s, s->offset,
					readl(s->cond_base_va + s->cond_offset) &
					s->cond_mask & s->mask);
			break;
		case PMUCAL_SET_BIT_ATOMIC:
			/* the firmware sets bit number "value" on its own */
			zuma_seq_writel(s, s->offset | 0xc000, s->value);
			break;
		case PMUCAL_WAIT: {
			unsigned int us;

			for (us = 0; us < 20000; us += 10) {
				if ((readl(s->base_va + s->offset) & s->mask) ==
				    s->value)
					break;
				udelay(10);
			}
			if (us == 20000) {
				zuma_stats.wait_errors++;
				zuma_stats.wait_error_offset = s->offset;
			}
			break;
		}
		case PMUCAL_DELAY:
			udelay(s->value);
			break;
		default:
			break;
		}
	}
}

static void zuma_seq_save(struct pmucal_seq *seq, unsigned int n)
{
	unsigned int i;

	for (i = 0; i < n; i++) {
		struct pmucal_seq *s = &seq[i];

		s->need_restore = false;
		if (s->access_type == PMUCAL_COND_SAVE_RESTORE &&
		    !zuma_seq_cond(s))
			continue;
		if (s->access_type != PMUCAL_SAVE_RESTORE &&
		    s->access_type != PMUCAL_COND_SAVE_RESTORE)
			continue;

		s->value = readl(s->base_va + s->offset) & s->mask;
		s->need_restore = true;
	}
}

static void zuma_seq_restore(struct pmucal_seq *seq, unsigned int n)
{
	unsigned int i;

	for (i = 0; i < n; i++) {
		struct pmucal_seq *s = &seq[i];

		if (!s->need_restore)
			continue;
		if (s->access_type == PMUCAL_COND_SAVE_RESTORE &&
		    !zuma_seq_cond(s))
			continue;

		s->need_restore = false;
		zuma_seq_write(s);
	}
}

static u32 zuma_flexpmu(unsigned int line, unsigned int word)
{
	return flexpmu ? readl(flexpmu + FLEXPMU_LINE(line) + 4 * word) : 0;
}

/*
 * A CPU says how deep its power-down may go before it asks the firmware for
 * it: its core alone, or its cluster too when it is the last one there.
 */
static const unsigned long zuma_clusters[] = { 0x0f, 0x70, 0x80 };

static int zuma_cpu_online(unsigned int cpu)
{
	zuma_pmu_write(ZUMA_CPU_INFORM(cpu), ZUMA_CPU_INFORM_C1);

	return 0;
}

static int zuma_cpu_offline(unsigned int cpu)
{
	unsigned int hint = ZUMA_CPU_INFORM_C2;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(zuma_clusters); i++) {
		struct cpumask left;

		if (!(zuma_clusters[i] & BIT(cpu)))
			continue;

		cpumask_and(&left, to_cpumask(&zuma_clusters[i]),
			    cpu_online_mask);
		if (cpumask_weight(&left) == 1)
			hint = ZUMA_CPU_INFORM_CPD;
	}

	zuma_pmu_write(ZUMA_CPU_INFORM(cpu), hint);

	return 0;
}

static void zuma_deadman(struct work_struct *work)
{
	pr_emerg("zuma-sleep: nobody confirmed the resume, restarting\n");
	emergency_restart();
}
static DECLARE_DELAYED_WORK(zuma_deadman_work, zuma_deadman);

static bool zuma_block_on(phys_addr_t pa);

/*
 * The kernel's clock driver takes each gate it knows into its own hand, and
 * such a gate no longer follows its clock controller when the power
 * controller asks the block to stop: the firmware then waits for the block
 * for ever.  For the sleep give them back, as the boot loader left them: a
 * clock that was running passes, one that was stopped is gated by itself.
 */
/*
 * A stage 2 memory protection unit comes out of its block's reset with the
 * protection of every stream on and nothing allowed: no master behind it
 * reaches memory, and the first transfer ends in a bus error. With no
 * hypervisor to own them the protection has to be taken off again, as
 * Google's driver does when pKVM is not there. The register is write-only: a
 * read of it ends in a bus error.
 */
#define ZUMA_S2MPU_PROT_EN_CLR	0x54
#define ZUMA_S2MPU_ALL_STREAMS	0xff

static const phys_addr_t zuma_s2mpus[] = {
	0x131f0000,	/* HSI2: UFS, PCIe */
	0x101f0000,	/* MISC */
	0x29c50000,	/* CPUCL0 */
	0x12090000,	/* HSI1 */
	0x11070000,	/* HSI0 */
	0x1ee70000,	/* G3D */
	0x19870000,	/* DPUF0 */
	0x19c70000,	/* DPUF1 */
	0x1a8a0000,	/* G2D */
	0x1a4a0000,	/* MFC */
	/* Komodo ISPFE S0, S1, S2, v9 as described in the board DT. */
	0x1c140000, 0x1c180000, 0x1c1c0000,
};

/* bring-up: how many of them, from the top of the list, are looked after */
static unsigned int s2mpu_nr = 1;
module_param(s2mpu_nr, uint, 0644);

static void zuma_s2mpu_open(void)
{
	unsigned int i;

	zuma_stats.s2mpus = 0;
	zuma_stats.s2mpu_mask = 0;
	if (!s2mpu)
		return;

	for (i = 0; i < ARRAY_SIZE(zuma_s2mpus) && i < s2mpu_nr; i++) {
		void __iomem *base = zuma_map(zuma_s2mpus[i]);

		if (i >= 10 && !(zuma_stats.cycle_up & KOMODO_ISPFE))
			continue;
		if (!base || !zuma_block_on(zuma_s2mpus[i]))
			continue;
		writel(ZUMA_S2MPU_ALL_STREAMS, base + ZUMA_S2MPU_PROT_EN_CLR);
		zuma_stats.s2mpus++;
		zuma_stats.s2mpu_mask |= BIT(i);
	}
}

static void zuma_gates_release(void)
{
	unsigned int i, j;

	zuma_nr_gate_saved = 0;
	if (!gates)
		return;

	for (i = 0; i < ARRAY_SIZE(zuma_gate_cmus); i++) {
		void __iomem *cmu = zuma_map(zuma_gate_cmus[i].cmu);

		if (!cmu || !zuma_block_on(zuma_gate_cmus[i].cmu))
			continue;

		for (j = 0; j < zuma_gate_cmus[i].nr; j++) {
			void __iomem *reg = cmu + zuma_gate_cmus[i].gates[j];
			u32 val = readl(reg), new;

			if (!(val & ZUMA_GATE_MANUAL) ||
			    zuma_nr_gate_saved == ARRAY_SIZE(zuma_gate_saved))
				continue;

			zuma_gate_saved[zuma_nr_gate_saved].reg = reg;
			zuma_gate_saved[zuma_nr_gate_saved].cmu = zuma_gate_cmus[i].cmu;
			zuma_gate_saved[zuma_nr_gate_saved++].val = val;

			new = (val & ~(ZUMA_GATE_MANUAL | ZUMA_GATE_AUTO)) |
			      ZUMA_GATE_CG_VAL;
			if (!(val & ZUMA_GATE_CG_VAL))
				new |= ZUMA_GATE_AUTO;
			writel(new, reg);
		}
	}
}

static void zuma_gates_retake(void)
{
	unsigned int i;

	for (i = 0; i < zuma_nr_gate_saved; i++)
		if (zuma_block_on(zuma_gate_saved[i].cmu))
			writel(zuma_gate_saved[i].val, zuma_gate_saved[i].reg);
	zuma_stats.gates = zuma_nr_gate_saved;
	zuma_nr_gate_saved = 0;
}

static void zuma_watch_report(struct work_struct *work)
{
	unsigned int i, lost = 0, changed = 0;

	for (i = 0; i < zuma_nr_watch; i++) {
		/* a block's own registers may be without their clock by now */
		zuma_watch[i].after = zuma_watch[i].late ?
			readl(zuma_watch[i].reg) : zuma_watch[i].before;
		if (zuma_watch[i].wake != zuma_watch[i].before)
			lost++;
		if (zuma_watch[i].after == zuma_watch[i].before)
			continue;
		changed++;
		pr_info("zuma-sleep: watch %pa: %#x before, %#x at the wake-up, %#x now\n",
			&zuma_watch[i].pa, zuma_watch[i].before,
			zuma_watch[i].wake, zuma_watch[i].after);
	}
	pr_info("zuma-sleep: watch: %u registers, %u differed at the wake-up, %u differ now\n",
		zuma_nr_watch, lost, changed);
}

static DECLARE_DELAYED_WORK(zuma_watch_work, zuma_watch_report);

/*
 * The blocks with a power switch of their own. The firmware takes the memory
 * interface down only once the bus blocks are idle, and a bus block is not
 * while a block that hangs off it is up; a block left up also comes back from
 * such a sleep with its clock controller reset. Google's kernel has every one
 * of them off by then, through its power domains. This kernel has no power
 * domains, so the blocks named in "pd_cycle" are taken down here, after every
 * driver has suspended, and brought back before any of them resumes: Google's
 * sequences, in the order of its pmucal_local_disable() and
 * pmucal_local_enable().
 */
#define ZUMA_PD_UP	1

#define ZUMA_CYCLE(_name, _status, _ac, _late) {			\
	.name = #_name, .status = _status, .ac = _ac, .late = _late,	\
	.on = zuma_##_name##_on, .nr_on = ARRAY_SIZE(zuma_##_name##_on), \
	.save = zuma_##_name##_save,					\
	.nr_save = ARRAY_SIZE(zuma_##_name##_save),			\
	.off = zuma_##_name##_off,					\
	.nr_off = ARRAY_SIZE(zuma_##_name##_off),			\
}

/* the GPU itself keeps nothing */
static struct pmucal_seq zuma_embedded_g3d_save[0];

static struct zuma_cycle {
	const char *name;
	u16 status;
	u32 ac;		/* its access controller, kept by the secure world */
	bool late;	/* up only once the memory protection units are open */
	struct pmucal_seq *on, *save, *off;
	unsigned int nr_on, nr_save, nr_off;
	bool was_on;
} zuma_cycles[] = {
	/* in the order they go down; they come up in the reverse one */
	ZUMA_CYCLE(embedded_g3d, 0x1c84, 0, true),	/* 0x1 */
	ZUMA_CYCLE(g3d, 0x1a84, 0x1ee10204, false),	/* 0x2 */
	ZUMA_CYCLE(dpuf0, 0x1d84, 0x19810204, false),	/* 0x4 */
	ZUMA_CYCLE(dpuf1, 0x1e04, 0x19c10204, false),	/* 0x8 */
	ZUMA_CYCLE(dpub, 0x1d04, 0x19410204, false),	/* 0x10 */
	ZUMA_CYCLE(hsi0, 0x2a84, 0x11010204, false),	/* 0x20 */
	ZUMA_CYCLE(g2d, 0x1e84, 0x1a810204, false),	/* 0x40 */
	ZUMA_CYCLE(gdc, 0x1f04, 0x1d410204, false),	/* 0x80 */
	ZUMA_CYCLE(gse, 0x1f84, 0x1d810204, false),	/* 0x100 */
	ZUMA_CYCLE(mcsc, 0x2004, 0x1d010204, false),	/* 0x200 */
	ZUMA_CYCLE(mfc, 0x2084, 0x1a410204, false),	/* 0x400 */
	ZUMA_CYCLE(rgbp, 0x2104, 0x1c410204, false),	/* 0x800 */
	ZUMA_CYCLE(tnr, 0x2184, 0x1cc10204, false),	/* 0x1000 */
	ZUMA_CYCLE(yuvp, 0x2204, 0x1c810204, false),	/* 0x2000 */
	ZUMA_CYCLE(aur, 0x2304, 0x20a10204, false),	/* 0x4000 */
	ZUMA_CYCLE(bw, 0x2384, 0x1a610204, false),	/* 0x8000 */
	ZUMA_CYCLE(eh, 0x2404, 0x16c10204, false),	/* 0x10000 */
	ZUMA_CYCLE(ispfe, 0x2484, 0x1c010204, false),	/* 0x20000 */
	ZUMA_CYCLE(tpu, 0x2504, 0x1a310204, false),	/* 0x40000 */
	ZUMA_CYCLE(hsi1, 0x2b04, 0x12010204, false),	/* 0x80000 */
};

static unsigned long pd_cycle;
module_param(pd_cycle, ulong, 0644);
MODULE_PARM_DESC(pd_cycle, "The blocks to power off for the sleep, a bit each in the order of the table (default=none)");

#define ZUMA_DPUF0	BIT(2)
#define ZUMA_DPUB_IDX	4
#define ZUMA_DPUB	BIT(ZUMA_DPUB_IDX)
#define ZUMA_HSI0	BIT(5)

/*
 * Komodo uses a flip-only KMS driver. Restore DPUB (DECON, DSIM and PHY)
 * on wake. DPUF0 has two ports on NOCL2AA and needs to go down. Save the
 * unscaled RGB plane used by gs-decon, while its trigger is masked.
 *
 * Offsets: Google's display/samsung cal_9865/regs-dpp.h and regs-decon.h.
 * Do not replay status, pending IRQs, reset or security registers.
 */
static bool keep_display;
module_param(keep_display, bool, 0444);
MODULE_PARM_DESC(keep_display, "Restore Komodo display and RGB plane after a DPUF0 cycle");

#define KOMODO_DECON	0x19470000
#define KOMODO_DMA	0x19900000
#define KOMODO_DPP	0x19930000
#define KOMODO_SRAMC	0x19950000
#define KOMODO_HDR	0x19960000
#define DECON_TRIG_CON	0x30
#define DECON_MASKED	BIT(4)
#define RDMA_ENABLE	0x00
#define RDMA_BUSY	BIT(2)
#define RDMA_IN_CTRL	0x08
#define RDMA_SIZE	0x1c
#define RDMA_BASE	0x40

static struct {
	phys_addr_t base;
	u16 offset;
	u32 value;
} komodo_plane[] = {
	/* Read DMA, RGB, one plane. */
	{ KOMODO_DMA, RDMA_ENABLE }, { KOMODO_DMA, 0x130 }, { KOMODO_DMA, 0x134 },
	{ KOMODO_DMA, 0x140 }, { KOMODO_DMA, RDMA_IN_CTRL },
	{ KOMODO_DMA, 0x10 }, { KOMODO_DMA, 0x14 }, { KOMODO_DMA, 0x18 },
	{ KOMODO_DMA, RDMA_SIZE }, { KOMODO_DMA, 0x50 }, { KOMODO_DMA, 0x54 },
	{ KOMODO_DMA, 0x80 }, { KOMODO_DMA, 0x100 },
	/* SRAM destination and mode, DPP format, dimensions and 1:1 scaler. */
	{ KOMODO_SRAMC, 0x14 }, { KOMODO_SRAMC, 0x10 },
	{ KOMODO_DPP, 0x38 }, { KOMODO_DPP, 0x3c }, { KOMODO_DPP, 0x80 },
	{ KOMODO_DPP, 0x84 }, { KOMODO_DPP, 0x88 }, { KOMODO_DPP, 0x8c },
	{ KOMODO_DPP, 0x90 }, { KOMODO_DPP, 0x94 },
	{ KOMODO_HDR, 0x0c }, { KOMODO_HDR, 0x20 },
	{ KOMODO_DMA, RDMA_BASE },
};

#include "zuma_sleep_display.h"
#include "zuma_sleep_cp.h"

static int komodo_plane_save(void)
{
	void __iomem *decon = zuma_map(KOMODO_DECON);
	void __iomem *dma = zuma_map(KOMODO_DMA);
	unsigned int i;

	if (!decon || !dma || !(readl(decon + DECON_TRIG_CON) & DECON_MASKED) ||
	    (readl(dma + RDMA_ENABLE) & RDMA_BUSY))
		return -EBUSY;
	if (readl(dma + RDMA_SIZE) != ((2992U << 16) | 1344) ||
	    ((readl(dma + RDMA_IN_CTRL) >> 8) & 0x3f) != 4 ||
	    !readl(dma + RDMA_BASE))
		return -EINVAL;

	for (i = 0; i < ARRAY_SIZE(komodo_plane); i++) {
		void __iomem *base = zuma_map(komodo_plane[i].base);

		komodo_plane[i].value = readl(base + komodo_plane[i].offset);
	}
	/* Only the outstanding transaction limit is writable here. */
	komodo_plane[0].value &= GENMASK(31, 24);
	return km_display_save();
}

static void komodo_plane_restore(void)
{
	unsigned int i;

	if (!(zuma_stats.cycle_up & ZUMA_DPUF0) ||
	    !(zuma_stats.s2mpu_mask & BIT(6)) || !zuma_block_on(KOMODO_DECON)) {
		pr_err("zuma-sleep: display not ready for plane restore\n");
		return;
	}
	for (i = 0; i < ARRAY_SIZE(komodo_plane); i++) {
		void __iomem *base = zuma_map(komodo_plane[i].base);

		writel(komodo_plane[i].value, base + komodo_plane[i].offset);
	}
	/* gs-decon requests a shadow update with its next normal flip. */
	zuma_stats.plane_restored = readl(zuma_map(KOMODO_DMA) + RDMA_SIZE) ==
				    ((2992U << 16) | 1344);
}

/* What a block's clock controller holds, as Google's pmucal_rae_restore_seq() puts it back. */
static void zuma_cycle_restore(struct pmucal_seq *seq, unsigned int n)
{
	unsigned int i, us;
	bool skip = false;

	for (i = 0; i < n; i++) {
		struct pmucal_seq *s = &seq[i];

		if (skip) {
			skip = false;
			continue;
		}

		switch (s->access_type) {
		case PMUCAL_SAVE_RESTORE:
			if (s->need_restore) {
				s->need_restore = false;
				zuma_seq_write(s);
			}
			break;
		case PMUCAL_CHECK_SKIP:
			skip = (readl(s->base_va + s->offset) & s->mask) ==
			       s->value;
			break;
		case PMUCAL_WAIT:
			for (us = 0; us < 5000; us++) {
				if ((readl(s->base_va + s->offset) & s->mask) ==
				    s->value)
					break;
				udelay(1);
			}
			if (us == 5000) {
				zuma_stats.wait_errors++;
				zuma_stats.wait_error_offset = s->offset;
			}
			break;
		case PMUCAL_WRITE:
			zuma_seq_write(s);
			break;
		default:
			break;
		}
	}
}

/*
 * DPUB is the parent of DPUF0. Even when we leave its power switch
 * alone, system sleep can reset the domain's access and clock state.
 * Pair the same TZPC calls as pmucal_local_disable/enable without
 * requesting a reset of the live DSI link.
 */
static int komodo_dpub_context(bool restore)
{
	struct zuma_cycle *c = &zuma_cycles[ZUMA_DPUB_IDX];
	struct arm_smccc_res res;

	if (!(readl(pmu + c->status) & 1))
		return -EHOSTDOWN;
	if (!restore)
		zuma_seq_save(c->save, c->nr_save);
	arm_smccc_smc(ZUMA_SMC_PREPARE_PD_ONOFF,
		      restore ? ZUMA_PD_UP : ZUMA_PD_DOWN,
		      c->ac, ZUMA_TZPC_GROUP, 0, 0, 0, 0, &res);
	if (res.a0) {
		pr_err("zuma-sleep: DPUB context %s failed: %ld\n",
		       restore ? "restore" : "save", (long)res.a0);
		return -EIO;
	}
	if (restore)
		zuma_cycle_restore(c->save, c->nr_save);
	return 0;
}

static void zuma_cycle_save(void)
{
	unsigned int i;

	zuma_stats.cycle_down = 0;
	zuma_stats.cycle_stuck = 0;
	zuma_stats.cycle_up = 0;
	zuma_stats.cycle_refused = 0;

	for (i = 0; i < ARRAY_SIZE(zuma_cycles); i++) {
		struct zuma_cycle *c = &zuma_cycles[i];

		c->was_on = (pd_cycle & BIT(i)) && (readl(pmu + c->status) & 1);
		if (c->was_on)
			zuma_seq_save(c->save, c->nr_save);
	}
}

static void zuma_cycle_down(void)
{
	struct arm_smccc_res res;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(zuma_cycles); i++) {
		struct zuma_cycle *c = &zuma_cycles[i];

		if (!c->was_on)
			continue;

		if (c->ac) {
			arm_smccc_smc(ZUMA_SMC_PREPARE_PD_ONOFF, ZUMA_PD_DOWN,
				      c->ac, ZUMA_TZPC_GROUP, 0, 0, 0, 0, &res);
			if (res.a0)
				zuma_stats.cycle_refused |= BIT(i);
		}
		zuma_seq_run(c->off, c->nr_off);
		zuma_stats.cycle_down |= BIT(i);
		if (readl(pmu + c->status) & 1)
			zuma_stats.cycle_stuck |= BIT(i);
	}
}

static void zuma_cycle_up(bool late)
{
	struct arm_smccc_res res;
	unsigned int i;

	for (i = ARRAY_SIZE(zuma_cycles); i-- > 0;) {
		struct zuma_cycle *c = &zuma_cycles[i];

		if (!c->was_on || c->late != late)
			continue;

		c->was_on = false;
		zuma_seq_run(c->on, c->nr_on);
		if (!(readl(pmu + c->status) & 1)) {
			pr_err("zuma-sleep: %s still off, skipping restore\n", c->name);
			continue;
		}
		if (c->ac) {
			arm_smccc_smc(ZUMA_SMC_PREPARE_PD_ONOFF, ZUMA_PD_UP,
				      c->ac, ZUMA_TZPC_GROUP, 0, 0, 0, 0, &res);
			if (res.a0)
				zuma_stats.cycle_refused |= BIT(i);
		}
		zuma_cycle_restore(c->save, c->nr_save);
		if (readl(pmu + c->status) & 1)
			zuma_stats.cycle_up |= BIT(i);
	}
}

static int komodo_video_child(struct device *child, const void *data)
{
	return child->class && !strcmp(child->class->name, "video4linux") &&
		str_has_prefix(dev_name(child), "video");
}

/* Check after user tasks are frozen. WirePlumber can have an idle fd open. */
static bool komodo_camera_idle(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(komodo_csis); i++) {
		struct device *parent = komodo_csis[i], *child;
		struct video_device *video;
		bool idle;

		if (!parent || !READ_ONCE(parent->driver))
			return false;
		child = device_find_child(parent, NULL, komodo_video_child);
		if (!child)
			return false;
		video = to_video_device(child);
		idle = video->queue && !vb2_is_streaming(video->queue);
		put_device(child);
		if (!idle)
			return false;
	}
	return true;
}

static int zuma_sleep_suspend(void *data)
{
	unsigned int cpu = smp_processor_id();

	zuma_armed = false;
	if (pm_suspend_target_state != PM_SUSPEND_MEM)
		return 0;
	/* S5400 lost PHONE_ACTIVE in SYS_SLEEP even with the pads retained. */
	if (!cp_trial && komodo_cpif && READ_ONCE(komodo_cpif->driver)) {
		pr_warn("zuma-sleep: refusing deep sleep with CPIF bound\n");
		return -EBUSY;
	}
	if (!enable)
		return keep_display ? -EBUSY : 0;

	/* samsung_clk_suspend() runs after us and reads nine HSI0 gates. */
	if (pd_cycle & ZUMA_HSI0)
		return -EOPNOTSUPP;
	if ((pd_cycle & KOMODO_ISPFE) &&
	    (!s2mpu || s2mpu_nr < ARRAY_SIZE(zuma_s2mpus) ||
	     !komodo_camera_idle() || !zuma_block_on(0x1c000000)))
		return -EBUSY;
	if (keep_display && (!(pd_cycle & ZUMA_DPUF0) || (pd_cycle & ZUMA_DPUB) ||
			     !s2mpu || s2mpu_nr < 7))
		return -EINVAL;
	if (keep_display && (!zuma_block_on(0x19400000) ||
			     !zuma_block_on(0x19800000)))
		return -EHOSTDOWN;

	zuma_stats.wait_errors = 0;
	zuma_stats.wait_error_offset = 0;
	zuma_stats.plane_restored = 0;
	if (keep_display) {
		int ret = komodo_plane_save();

		if (ret) {
			pr_warn("zuma-sleep: plane save refused: %d\n", ret);
			return ret;
		}
		if (cp_trial) {
			ret = km_cp_enter();
			if (ret) {
				pr_info("zuma-sleep: CP preflight refused %d\n", ret);
				return ret;
			}
		}
		ret = komodo_dpub_context(false);
		if (ret) {
			if (cp_trial)
				km_cp_finish(true);
			return ret;
		}
	}

	zuma_pmu_write(ZUMA_WAKEUP_STAT, 0);
	zuma_pmu_write(ZUMA_WAKEUP_INT_EN, wakeup_int_en);
	zuma_pmu_write(ZUMA_WAKEUP2_STAT, 0);
	zuma_pmu_write(ZUMA_WAKEUP2_INT_EN, wakeup2_int_en);

	zuma_stats.apsoc_before = zuma_flexpmu(FLEXPMU_AP_COUNT_SLEEP, 1);
	zuma_stats.mif_before = zuma_flexpmu(FLEXPMU_MIF_COUNT_SLEEP, 1);
	zuma_stats.sw_flag[0] = zuma_flexpmu(FLEXPMU_SW_FLAG, 1);
	zuma_stats.mif_always_on = zuma_flexpmu(FLEXPMU_MIF_ALWAYS_ON, 1);

	zuma_stats.top_out[0] = readl(pmu + ZUMA_TOP_OUT);
	zuma_pmu_write(ZUMA_CPU_INFORM(cpu), sleep_hint);
	zuma_seq_save(zuma_save_sleep, ARRAY_SIZE(zuma_save_sleep));
	zuma_seq_run(zuma_enter_sleep, ARRAY_SIZE(zuma_enter_sleep));
	zuma_cycle_save();
	zuma_gates_release();
	zuma_cycle_down();

	zuma_armed = true;
	zuma_stats.suspends++;
	if (cp_trial)
		km_cp_core_guard();

	return 0;
}

static void zuma_sleep_resume(void *data)
{
	unsigned int cpu = smp_processor_id();
	unsigned int i;
	int display_ret = 0;

	if (!zuma_armed)
		return;
	zuma_armed = false;

	/* On Komodo the exit sequence releases the retained GPIO pads. */
	if (cp_trial)
		km_cp_restore();
	zuma_stats.wakeup_stat = readl(pmu + ZUMA_WAKEUP_STAT);
	zuma_stats.wakeup2_stat = readl(pmu + ZUMA_WAKEUP2_STAT);
	for (i = 0; i < 3; i++)
		zuma_stats.eint_mask[i] = readl(pmu + ZUMA_EINT_WAKEUP_MASK(i));
	zuma_stats.apsoc_after = zuma_flexpmu(FLEXPMU_AP_COUNT_SLEEP, 1);
	zuma_stats.mif_after = zuma_flexpmu(FLEXPMU_MIF_COUNT_SLEEP, 1);
	zuma_stats.sw_flag[1] = zuma_flexpmu(FLEXPMU_SW_FLAG, 1);
	if (zuma_stats.mif_after == zuma_stats.mif_before)
		pr_info("zuma-sleep: the memory interface stayed up, its users %#x before, %#x after (flags %#x %#x), always-on flag was %u\n",
			(zuma_stats.sw_flag[0] >> 16) & 0xff,
			(zuma_stats.sw_flag[1] >> 16) & 0xff,
			zuma_stats.sw_flag[0], zuma_stats.sw_flag[1],
			zuma_stats.mif_always_on);

	zuma_stats.top_out[1] = readl(pmu + ZUMA_TOP_OUT);
	for (i = 0; i < zuma_nr_watch; i++)
		zuma_watch[i].wake = readl(zuma_watch[i].reg);
	if (zuma_nr_watch)
		schedule_delayed_work(&zuma_watch_work, watch_delay_ms * HZ / 1000);

	/* the firmware counts the times it took the SoC down */
	if (zuma_stats.apsoc_after == zuma_stats.apsoc_before) {
		zuma_stats.early++;
		zuma_seq_run(zuma_early_sleep, ARRAY_SIZE(zuma_early_sleep));
	} else {
		zuma_stats.sleeps++;
		zuma_seq_run(zuma_exit_sleep, ARRAY_SIZE(zuma_exit_sleep));
	}
	if (cp_trial)
		km_cp_finish(true);
	zuma_stats.top_out[2] = readl(pmu + ZUMA_TOP_OUT);
	zuma_seq_restore(zuma_save_sleep, ARRAY_SIZE(zuma_save_sleep));
	if (keep_display)
		display_ret = komodo_dpub_context(true);
	zuma_cycle_up(false);
	zuma_s2mpu_open();
	if (keep_display && !display_ret) {
		komodo_plane_restore();
		if (zuma_stats.plane_restored)
			display_ret = km_display_restore();
	}
	if (display_ret) {
		pr_err("zuma-sleep: display restart failed: %d\n", display_ret);
		zuma_stats.cycle_refused |= ZUMA_DPUB;
	}
	zuma_cycle_up(true);
	zuma_gates_retake();
	if (cp_trial)
		km_cp_finish(false);
	zuma_pmu_write(ZUMA_CPU_INFORM(cpu), ZUMA_CPU_INFORM_C1);

	pr_info("zuma-sleep: %s, wake-up status %#x %#x, SoC down count %u -> %u, memory %u -> %u\n",
		zuma_stats.apsoc_after == zuma_stats.apsoc_before ?
		"the SoC stayed up" : "the SoC slept",
		zuma_stats.wakeup_stat, zuma_stats.wakeup2_stat,
		zuma_stats.apsoc_before, zuma_stats.apsoc_after,
		zuma_stats.mif_before, zuma_stats.mif_after);
	pr_info("zuma-sleep: TOP_OUT %#x before, %#x at the wake-up, %#x now; %u firmware writes refused (last %#x); %u clock gates handed back; %u memory protection units opened (%#x)\n",
		zuma_stats.top_out[0], zuma_stats.top_out[1],
		zuma_stats.top_out[2], zuma_stats.smc_errors,
		zuma_stats.smc_error_offset, zuma_stats.gates,
		zuma_stats.s2mpus, zuma_stats.s2mpu_mask);
	if (zuma_stats.cycle_down || zuma_stats.wait_errors)
		pr_info("zuma-sleep: blocks taken down %#x (still on after it %#x), up again %#x, access control refused %#x, %u waits timed out (last %#x)\n",
			zuma_stats.cycle_down, zuma_stats.cycle_stuck,
			zuma_stats.cycle_up, zuma_stats.cycle_refused,
			zuma_stats.wait_errors, zuma_stats.wait_error_offset);

	if (deadman_s)
		schedule_delayed_work(&zuma_deadman_work, deadman_s * HZ);
}

static const struct syscore_ops zuma_sleep_syscore_ops = {
	.suspend = zuma_sleep_suspend,
	.resume = zuma_sleep_resume,
};

static struct syscore zuma_sleep_syscore = {
	.ops = &zuma_sleep_syscore_ops,
};

/* Find a buffer the firmware exports, as Google's acpm_get_buffer() does. */
static void __iomem *zuma_acpm_buffer(void __iomem *sram, const char *name)
{
	u32 plugins = readl(sram + ZUMA_APM_INITDATA);
	u32 nr = readl(sram + ZUMA_APM_INITDATA + 4);
	u32 i;

	for (i = 0; i < nr && i < 32; i++) {
		u32 ops, next, guard = 0;

		if (plugins + 48 * i + 16 > ZUMA_APM_SRAM_SIZE)
			break;
		ops = readl(sram + plugins + 48 * i + 12);
		if (!ops || ops + 72 > ZUMA_APM_SRAM_SIZE)
			continue;

		next = readl(sram + ops + 68);
		while (next && next + 24 <= ZUMA_APM_SRAM_SIZE && guard++ < 32) {
			char buf[13] = {};
			u32 addr = readl(sram + next + 4);
			unsigned int k;

			for (k = 0; k < 3; k++) {
				u32 w = readl(sram + next + 12 + 4 * k);

				memcpy(buf + 4 * k, &w, 4);
			}
			if (!strcmp(buf, name) &&
			    addr + 0x400 <= ZUMA_APM_SRAM_SIZE)
				return sram + addr;
			next = readl(sram + next + 8);
		}
	}

	return NULL;
}

/* Is the power domain a block's registers sit in switched on? */
static bool zuma_block_on(phys_addr_t pa)
{
	static const struct {
		u16 block;	/* address >> 20 */
		u16 status;
	} pd[] = {
		{ 0x1ee, 0x1a84 }, { 0x194, 0x1d04 }, { 0x198, 0x1d84 },
		{ 0x19c, 0x1e04 }, { 0x1a8, 0x1e84 }, { 0x1d4, 0x1f04 },
		{ 0x1d8, 0x1f84 }, { 0x1d0, 0x2004 }, { 0x1a4, 0x2084 },
		{ 0x1c4, 0x2104 }, { 0x1cc, 0x2184 }, { 0x1c8, 0x2204 },
		{ 0x190, 0x2284 }, { 0x20a, 0x2304 }, { 0x1a6, 0x2384 },
		{ 0x16c, 0x2404 }, { 0x1c0, 0x2484 }, { 0x1a3, 0x2504 },
		{ 0x1c1, 0x2484 }, /* ISPFE memory interfaces */
		{ 0x110, 0x2a84 }, { 0x120, 0x2b04 }, { 0x260, 0x2804 },
		{ 0x264, 0x2884 }, { 0x268, 0x2904 }, { 0x26c, 0x2984 },
		{ 0x270, 0x2a04 },
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(pd); i++)
		if (pd[i].block == pa >> 20)
			return readl(pmu + pd[i].status) & 1;

	return true;
}

/* Google's one-time setup for sleep: what of it differs from what is there? */
static int zuma_lpm_show(struct seq_file *m, void *unused)
{
	bool apply = m->private;
	unsigned int i, diff = 0, off = 0;

	for (i = 0; i < ARRAY_SIZE(zuma_lpm_init); i++) {
		struct pmucal_seq *s = &zuma_lpm_init[i];
		u32 cur;

		if (!zuma_block_on(s->base_pa)) {
			seq_printf(m, "off   %-40s %#x+%#06x\n", s->sfr_name,
				   (u32)s->base_pa, s->offset);
			off++;
			continue;
		}

		cur = readl(s->base_va + s->offset);
		if ((cur & s->mask) == (s->value & s->mask))
			continue;

		diff++;
		seq_printf(m, "%s %-40s %#x+%#06x is %#x, mask %#x wants %#x\n",
			   apply ? "set  " : "diff ", s->sfr_name,
			   (u32)s->base_pa, s->offset, cur, s->mask, s->value);
		if (apply)
			zuma_seq_write(s);
	}
	seq_printf(m, "%u of %zu differ, %u in blocks that are off\n", diff,
		   ARRAY_SIZE(zuma_lpm_init), off);

	return 0;
}

static int zuma_lpm_open(struct inode *inode, struct file *file)
{
	return single_open(file, zuma_lpm_show, inode->i_private);
}

static const struct file_operations zuma_lpm_fops = {
	.open = zuma_lpm_open,
	.read = seq_read,
	.llseek = seq_lseek,
	.release = single_release,
};

/* The firmware's own view: every line of its debug buffer. */
static int zuma_flexpmu_show(struct seq_file *m, void *unused)
{
	unsigned int i;

	for (i = 0; i < FLEXPMU_LINES; i++)
		seq_printf(m, "%2u: %08x %08x\n", i, zuma_flexpmu(i, 0),
			   zuma_flexpmu(i, 1));

	return 0;
}
DEFINE_SHOW_ATTRIBUTE(zuma_flexpmu);

/*
 * The firmware's power statistics (struct soc_stats and struct pmu_stats of
 * Google's acpm_power_stats.h): who asks for the memory interface, how often
 * each sleep mode was entered. Read only: the kernel faults on a write to the
 * firmware's memory.
 */
static void __iomem *soc_stats, *pmu_stats;

static u64 zuma_stat64(void __iomem *base, unsigned int index)
{
	return readl(base + 8 * index) | (u64)readl(base + 8 * index + 4) << 32;
}

static int zuma_fwstats_show(struct seq_file *m, void *unused)
{
	static const char * const modes[] = {
		"sicd", "sleep", "sleep-slcmon", "sleep-hsi1on", "stop",
	};
	static const char * const users[] = { "aoc", "gsa", "tpu", "aur" };
	unsigned int i;

	if (!soc_stats) {
		seq_puts(m, "no statistics buffer\n");
		return 0;
	}
	for (i = 0; i < 5; i++)
		seq_printf(m, "mode %s: entered %llu, early wake-ups %llu, errors %llu, entry %llu exit %llu\n",
			   modes[i], zuma_stat64(soc_stats, 6 * i),
			   zuma_stat64(soc_stats, 6 * i + 1),
			   zuma_stat64(soc_stats, 6 * i + 2),
			   zuma_stat64(soc_stats, 6 * i + 4),
			   zuma_stat64(soc_stats, 6 * i + 5));
	for (i = 0; i < 5; i++)
		seq_printf(m, "memory in %s: down %llu, last down %llu up %llu\n",
			   modes[i], zuma_stat64(soc_stats, 30 + 4 * i),
			   zuma_stat64(soc_stats, 30 + 4 * i + 2),
			   zuma_stat64(soc_stats, 30 + 4 * i + 3));
	for (i = 0; i < 4; i++)
		seq_printf(m, "memory user %s: asked %llu times, last up %llu down %llu%s\n",
			   users[i], zuma_stat64(soc_stats, 50 + 4 * i),
			   zuma_stat64(soc_stats, 50 + 4 * i + 2),
			   zuma_stat64(soc_stats, 50 + 4 * i + 3),
			   zuma_stat64(soc_stats, 50 + 4 * i + 2) >
			   zuma_stat64(soc_stats, 50 + 4 * i + 3) ?
			   " HOLDS IT NOW" : "");
	if (pmu_stats)
		seq_printf(m, "memory power asked by gsa: %llu times, last up %llu down %llu\n",
			   zuma_stat64(pmu_stats, 0), zuma_stat64(pmu_stats, 2),
			   zuma_stat64(pmu_stats, 3));

	return 0;
}
DEFINE_SHOW_ATTRIBUTE(zuma_fwstats);

/* Which power blocks are on: the STATUS register of each PMU block. */
static int zuma_blocks_show(struct seq_file *m, void *unused)
{
	static const struct {
		const char *name;
		u16 pmu;
	} blocks[] = {
		{ "g3d", 0x1a80 }, { "embedded_g3d", 0x1c80 }, { "dpub", 0x1d00 },
		{ "dpuf0", 0x1d80 }, { "dpuf1", 0x1e00 }, { "g2d", 0x1e80 },
		{ "gdc", 0x1f00 }, { "gse", 0x1f80 }, { "mcsc", 0x2000 },
		{ "mfc", 0x2080 }, { "rgbp", 0x2100 }, { "tnr", 0x2180 },
		{ "yuvp", 0x2200 }, { "aoc", 0x2280 }, { "aur", 0x2300 },
		{ "bw", 0x2380 }, { "eh", 0x2400 }, { "ispfe", 0x2480 },
		{ "tpu", 0x2500 }, { "nocl0", 0x2800 }, { "nocl1a", 0x2880 },
		{ "nocl1b", 0x2900 }, { "nocl2aa", 0x2980 },
		{ "nocl2ab", 0x2a00 }, { "hsi0", 0x2a80 }, { "hsi1", 0x2b00 },
		{ "hsi2", 0x2b80 },
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(blocks); i++)
		seq_printf(m, "%s %s (configuration %#x status %#x)\n",
			   blocks[i].name,
			   readl(pmu + blocks[i].pmu + 4) & 1 ? "ON" : "off",
			   readl(pmu + blocks[i].pmu),
			   readl(pmu + blocks[i].pmu + 4));

	return 0;
}
DEFINE_SHOW_ATTRIBUTE(zuma_blocks);

static int zuma_status_show(struct seq_file *m, void *unused)
{
	unsigned int i;

	seq_printf(m, "suspends %u, the SoC slept %u, stayed up %u\n",
		   zuma_stats.suspends, zuma_stats.sleeps, zuma_stats.early);
	seq_printf(m, "last: SoC down count %u -> %u, memory down count %u -> %u\n",
		   zuma_stats.apsoc_before, zuma_stats.apsoc_after,
		   zuma_stats.mif_before, zuma_stats.mif_after);
	seq_printf(m, "last: wake-up status %#x %#x, EINT masks %#x %#x %#x, clock gates handed back %u\n",
		   zuma_stats.wakeup_stat, zuma_stats.wakeup2_stat,
		   zuma_stats.eint_mask[0], zuma_stats.eint_mask[1],
		   zuma_stats.eint_mask[2], zuma_stats.gates);
	seq_printf(m, "cycle: down %#x stuck %#x up %#x refused %#x waits %u last %#x plane restored %u\n",
		   zuma_stats.cycle_down, zuma_stats.cycle_stuck,
		   zuma_stats.cycle_up, zuma_stats.cycle_refused,
		   zuma_stats.wait_errors, zuma_stats.wait_error_offset,
		   zuma_stats.plane_restored);
	seq_printf(m, "now: SoC down count %u, memory down count %u, firmware buffer %s\n",
		   zuma_flexpmu(FLEXPMU_AP_COUNT_SLEEP, 1),
		   zuma_flexpmu(FLEXPMU_MIF_COUNT_SLEEP, 1),
		   flexpmu ? "found" : "missing");
	seq_printf(m, "restored interfaces: %#x\n", zuma_stats.s2mpu_mask);
	if (cp_trial)
		km_cp_report(m);
	seq_printf(m, "now: wake-up enables %#x %#x, status %#x %#x, EINT masks %#x %#x %#x\n",
		   readl(pmu + ZUMA_WAKEUP_INT_EN),
		   readl(pmu + ZUMA_WAKEUP2_INT_EN),
		   readl(pmu + ZUMA_WAKEUP_STAT), readl(pmu + ZUMA_WAKEUP2_STAT),
		   readl(pmu + ZUMA_EINT_WAKEUP_MASK(0)),
		   readl(pmu + ZUMA_EINT_WAKEUP_MASK(1)),
		   readl(pmu + ZUMA_EINT_WAKEUP_MASK(2)));
	seq_puts(m, "now: CPU hints");
	for (i = 0; i < 8; i++)
		seq_printf(m, " %u", readl(pmu + ZUMA_CPU_INFORM(i)));
	seq_putc(m, '\n');

	return 0;
}
DEFINE_SHOW_ATTRIBUTE(zuma_status);

static ssize_t zuma_alive_write(struct file *file, const char __user *buf,
				size_t count, loff_t *ppos)
{
	cancel_delayed_work_sync(&zuma_deadman_work);

	return count;
}

static const struct file_operations zuma_alive_fops = {
	.write = zuma_alive_write,
	.llseek = noop_llseek,
};

/*
 * Bring-up: switch a block that nothing uses off for good, as Google's
 * exynos-pd does: the access controller saved, the block's clock controller
 * told, then the PMU.
 */
static const struct {
	const char *name;
	phys_addr_t cmu;
	u16 pmu;
	u32 ac;
} zuma_pds[] = {
	{ "hsi1", 0x12000000, 0x2b00, 0x12010204 },
	{ "g2d", 0x1a800000, 0x1e80, 0x1a810204 },
	{ "gdc", 0x1d400000, 0x1f00, 0x1d410204 },
	{ "gse", 0x1d800000, 0x1f80, 0x1d810204 },
	{ "mcsc", 0x1d000000, 0x2000, 0x1d010204 },
	{ "mfc", 0x1a400000, 0x2080, 0x1a410204 },
	{ "rgbp", 0x1c400000, 0x2100, 0x1c410204 },
	{ "tnr", 0x1cc00000, 0x2180, 0x1cc10204 },
	{ "yuvp", 0x1c800000, 0x2200, 0x1c810204 },
	{ "aur", 0x20a00000, 0x2300, 0x20a10204 },
	{ "tpu", 0x1a300000, 0x2500, 0x1a310204 },
	{ "bw", 0x1a600000, 0x2380, 0x1a610204 },
	{ "eh", 0x16c00000, 0x2400, 0x16c10204 },
	{ "ispfe", 0x1c000000, 0x2480, 0x1c010204 },
	{ "dpuf1", 0x19c00000, 0x1e00, 0x19c10204 },
};

static ssize_t zuma_pd_off_write(struct file *file, const char __user *ubuf,
				 size_t count, loff_t *ppos)
{
	struct arm_smccc_res res;
	void __iomem *cmu;
	char name[16] = {};
	unsigned int i, n;
	u32 opt;

	if (!count || count >= sizeof(name))
		return -EINVAL;
	if (copy_from_user(name, ubuf, count))
		return -EFAULT;
	strim(name);

	for (i = 0; i < ARRAY_SIZE(zuma_pds); i++)
		if (!strcmp(zuma_pds[i].name, name))
			break;
	if (i == ARRAY_SIZE(zuma_pds))
		return -ENOENT;
	if (!(readl(pmu + zuma_pds[i].pmu + 4) & 1))
		return count;

	cmu = zuma_map(zuma_pds[i].cmu);
	if (!cmu)
		return -ENOMEM;

	arm_smccc_smc(ZUMA_SMC_PREPARE_PD_ONOFF, ZUMA_PD_DOWN, zuma_pds[i].ac,
		      ZUMA_TZPC_GROUP, 0, 0, 0, 0, &res);
	if (res.a0) {
		pr_err("zuma-sleep: %s: access controller save: %ld\n", name,
		       (long)res.a0);
		return -EIO;
	}

	opt = readl(cmu + ZUMA_CMU_CONTROLLER_OPTION);
	writel(opt & ~BIT(24), cmu + ZUMA_CMU_CONTROLLER_OPTION);
	zuma_pmu_write(zuma_pds[i].pmu, 0);
	for (n = 0; n < 5000; n++) {
		if (!(readl(pmu + zuma_pds[i].pmu + 4) & 1))
			break;
		udelay(1);
	}
	pr_info("zuma-sleep: %s off: clock controller option was %#x, status %#x after %u us\n",
		name, opt, readl(pmu + zuma_pds[i].pmu + 4), n);

	return n == 5000 ? -ETIMEDOUT : count;
}

static const struct file_operations zuma_pd_off_fops = {
	.write = zuma_pd_off_write,
	.llseek = noop_llseek,
};

/* "clear", or the addresses of the registers to watch, in hexadecimal */
static ssize_t zuma_watch_write(struct file *file, const char __user *ubuf,
				size_t count, loff_t *ppos)
{
	char *buf, *p, *tok;
	u64 pa;

	buf = memdup_user_nul(ubuf, count);
	if (IS_ERR(buf))
		return PTR_ERR(buf);

	p = buf;
	while ((tok = strsep(&p, " \n")) != NULL) {
		void __iomem *base;

		if (!*tok)
			continue;
		if (!strcmp(tok, "clear")) {
			zuma_nr_watch = 0;
			continue;
		}
		if (kstrtou64(tok, 16, &pa) || (pa & 3) ||
		    zuma_nr_watch == ARRAY_SIZE(zuma_watch))
			break;
		base = zuma_map(pa & ~(phys_addr_t)0xffff);
		if (!base)
			break;
		zuma_watch[zuma_nr_watch].pa = pa;
		zuma_watch[zuma_nr_watch].reg = base + (pa & 0xffff);
		/* read now, while the caller knows the register answers */
		zuma_watch[zuma_nr_watch].before = readl(base + (pa & 0xffff));
		zuma_watch[zuma_nr_watch].late = watch_late;
		zuma_nr_watch++;
	}
	kfree(buf);

	return tok ? -EINVAL : count;
}

static const struct file_operations zuma_watch_fops = {
	.write = zuma_watch_write,
	.llseek = noop_llseek,
};

static void zuma_sleep_unmap(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(komodo_csis); i++)
		put_device(komodo_csis[i]);
	if (cp_trial)
		km_cp_put();
	put_device(komodo_cpif);
	if (apm_sram)
		iounmap(apm_sram);
	while (zuma_nr_maps)
		iounmap(zuma_maps[--zuma_nr_maps].va);
}

static int __init zuma_sleep_init(void)
{
	unsigned int i;
	int ret;

	if (!of_machine_is_compatible("google,zumapro") &&
	    !of_machine_is_compatible("google,zuma"))
		return -ENODEV;

	pmu = zuma_map(ZUMA_PMU_BASE);
	if (!pmu)
		return -ENOMEM;

	if (of_machine_is_compatible("google,zumapro-komodo")) {
		komodo_cpif = bus_find_device_by_name(&platform_bus_type, NULL, "cpif");
		komodo_csis[0] = bus_find_device_by_name(&platform_bus_type, NULL, "1c040000.csis");
		komodo_csis[1] = bus_find_device_by_name(&platform_bus_type, NULL, "1c050000.csis");
	}

	if (cp_trial) {
		ret = km_cp_init();
		if (ret)
			goto err_unmap;
	}
	ret = zuma_map_seq(zuma_lpm_init, ARRAY_SIZE(zuma_lpm_init));
	ret = ret ?: zuma_map_seq(zuma_enter_sleep, ARRAY_SIZE(zuma_enter_sleep));
	for (i = 0; i < ARRAY_SIZE(zuma_cycles) && !ret; i++) {
		ret = zuma_map_seq(zuma_cycles[i].on, zuma_cycles[i].nr_on);
		ret = ret ?: zuma_map_seq(zuma_cycles[i].save,
					  zuma_cycles[i].nr_save);
		ret = ret ?: zuma_map_seq(zuma_cycles[i].off,
					  zuma_cycles[i].nr_off);
	}
	ret = ret ?: zuma_map_seq(zuma_save_sleep, ARRAY_SIZE(zuma_save_sleep));
	ret = ret ?: zuma_map_seq(zuma_exit_sleep, ARRAY_SIZE(zuma_exit_sleep));
	ret = ret ?: zuma_map_seq(zuma_early_sleep, ARRAY_SIZE(zuma_early_sleep));
	if (ret)
		goto err_unmap;

	for (i = 0; i < ARRAY_SIZE(zuma_gate_cmus); i++)
		if (!zuma_map(zuma_gate_cmus[i].cmu)) {
			ret = -ENOMEM;
			goto err_unmap;
		}
	for (i = 0; i < ARRAY_SIZE(zuma_s2mpus); i++)
		if (!zuma_map(zuma_s2mpus[i])) {
			ret = -ENOMEM;
			goto err_unmap;
		}

	if (keep_display) {
		if (!of_machine_is_compatible("google,zumapro-komodo")) {
			ret = -ENODEV;
			goto err_unmap;
		}
		if (km_display_map()) {
			ret = -ENOMEM;
			goto err_unmap;
		}
		for (i = 0; i < ARRAY_SIZE(komodo_plane); i++)
			if (!zuma_map(komodo_plane[i].base)) {
				ret = -ENOMEM;
				goto err_unmap;
			}
	}

	apm_sram = ioremap(ZUMA_APM_SRAM, ZUMA_APM_SRAM_SIZE);
	if (apm_sram) {
		flexpmu = zuma_acpm_buffer(apm_sram, "FLEXPMU_DBG");
		soc_stats = zuma_acpm_buffer(apm_sram, "SOC_STATS");
		pmu_stats = zuma_acpm_buffer(apm_sram, "PMU_STATS");
		if (!flexpmu)
			pr_warn("zuma-sleep: no firmware debug buffer, every resume counts as an early wake-up\n");
	}

	ret = cpuhp_setup_state(CPUHP_AP_ONLINE_DYN, "soc/zuma-sleep:online",
				zuma_cpu_online, zuma_cpu_offline);
	if (ret < 0)
		goto err_unmap;
	zuma_cpuhp = ret;

	/* A VT switch would restart scanout between DPMS off and syscore. */
	if (keep_display)
		pm_set_vt_switch(0);
	register_syscore(&zuma_sleep_syscore);

	zuma_dir = debugfs_create_dir("zuma_sleep", NULL);
	debugfs_create_file("status", 0400, zuma_dir, NULL, &zuma_status_fops);
	debugfs_create_file("lpm_check", 0400, zuma_dir, NULL, &zuma_lpm_fops);
	debugfs_create_file("lpm_apply", 0400, zuma_dir, (void *)1,
			    &zuma_lpm_fops);
	debugfs_create_file("alive", 0200, zuma_dir, NULL, &zuma_alive_fops);
	/* Persistent power-off is unsafe for the Komodo camera and media clients. */
	if (!of_machine_is_compatible("google,zumapro-komodo"))
		debugfs_create_file("pd_off", 0200, zuma_dir, NULL, &zuma_pd_off_fops);
	debugfs_create_file("watch", 0200, zuma_dir, NULL, &zuma_watch_fops);
	debugfs_create_file("flexpmu", 0400, zuma_dir, NULL, &zuma_flexpmu_fops);
	debugfs_create_file("fwstats", 0400, zuma_dir, NULL, &zuma_fwstats_fops);
	debugfs_create_file("blocks", 0400, zuma_dir, NULL, &zuma_blocks_fops);

	return 0;

err_unmap:
	zuma_sleep_unmap();
	return ret;
}
module_init(zuma_sleep_init);

static void __exit zuma_sleep_exit(void)
{
	debugfs_remove_recursive(zuma_dir);
	cancel_delayed_work_sync(&zuma_deadman_work);
	cancel_delayed_work_sync(&zuma_watch_work);
	unregister_syscore(&zuma_sleep_syscore);
	if (keep_display)
		pm_set_vt_switch(1);
	cpuhp_remove_state_nocalls(zuma_cpuhp);
	zuma_sleep_unmap();
}
module_exit(zuma_sleep_exit);

MODULE_DESCRIPTION("Tensor G3/G4 system sleep");
MODULE_LICENSE("GPL");
