// SPDX-License-Identifier: GPL-2.0-only
/*
 * Cirrus Logic (Lion Semiconductor) LN8411 switched capacitor direct
 * charger, as the Pixel 9 Pro (zumapro) uses it with USB PD PPS.
 *
 * The LN8411 divides VBUS by four (or two) straight into the battery, so
 * the charge current is set at the adapter: this driver asks a USB PD PPS
 * source, through the TCPM power supply, for a voltage and a current limit
 * and walks them until the adapter's current is the input current that the
 * battery's charge current needs, then holds the battery at its charge
 * voltage by lowering the adapter's voltage. While the charge pump runs the
 * main charger (MAX77779) has its input off: its charge behaviour is
 * force-discharge, and it goes back to auto once the adapter is back on a
 * fixed PDO.
 *
 * Charging this way only starts when it is asked for (charge_behaviour
 * auto, see the auto_start parameter), on a PPS adapter, with the battery
 * between 3.5 and 4.25 V and inside its temperature window. It hands back
 * to the main charger once the battery current in CV falls under the
 * handover current, and stops on any doubt: an unplug, a fault, the charge
 * pump not switching, the battery or the chip too hot.
 *
 * Register sequences and the adapter walk follow Google's GPL driver
 * (google-modules/bms ln8411_driver.c, Android 15 QPR2, "Integration guide
 * V1.0"), cut down to wired PPS charging.
 */

#include <linux/bitfield.h>
#include <linux/bits.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/i2c.h>
#include <linux/jiffies.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pm_wakeup.h>
#include <linux/power_supply.h>
#include <linux/property.h>
#include <linux/regmap.h>
#include <linux/thermal.h>
#include <linux/workqueue.h>

#define LN8411_DEVICE_ID		0x00
#define LN8411_VBAT_OVP			0x01
#define  LN8411_VBAT_OVP_MASK		BIT(5)
#define  LN8411_VBAT_OVP_CFG		GENMASK(4, 0)
#define LN8411_VUSB_OVP			0x03
#define LN8411_VWPC_OVP			0x04
#define LN8411_IBUS_OCP			0x05
#define LN8411_IBUS_UCP			0x06
#define LN8411_PMID2OUT_OVP		0x07
#define LN8411_PMID2OUT_UVP		0x08
#define LN8411_CONVERTER		0x09
#define  LN8411_VBUS_ERRORLO_STAT	BIT(4)
#define  LN8411_VBUS_ERRORHI_STAT	BIT(3)
#define LN8411_CTRL1			0x0a
#define  LN8411_CP_EN			BIT(7)
#define  LN8411_QB_EN			BIT(6)
#define  LN8411_WPCGATE_EN		BIT(4)
#define  LN8411_OVPGATE_EN		BIT(3)
#define LN8411_CTRL2			0x0b
#define LN8411_CTRL4			0x0d
#define  LN8411_TSBAT_EN_PIN		BIT(3)
#define  LN8411_MODE			GENMASK(2, 0)
#define  LN8411_MODE_FWD4TO1		0
#define  LN8411_MODE_FWD2TO1		1
#define LN8411_INT_STAT			0x0f
#define  LN8411_VWPC_INSERT_STAT	BIT(1)
#define  LN8411_VUSB_INSERT_STAT	BIT(0)
#define LN8411_ADC_CTRL			0x14
#define  LN8411_ADC_EN			BIT(7)
#define LN8411_ADC_FN_DISABLE1		0x15
#define  LN8411_VUSB_ADC_DIS		BIT(6)
#define  LN8411_VWPC_ADC_DIS		BIT(5)
#define  LN8411_IBAT_ADC_DIS		BIT(2)
#define  LN8411_TSBAT_ADC_DIS		BIT(1)
#define LN8411_IBUS_ADC1		0x16
#define LN8411_COMP_FLAG1		0x2c
#define  LN8411_ADC_DONE_FLAG		BIT(2)
#define LN8411_ADC_CTRL2		0x2d
#define LN8411_INT_MASK_2		0x32
#define  LN8411_PAUSE_INT_UPDATE	BIT(7)
#define  LN8411_CLEAR_INT		BIT(6)
#define LN8411_LION_CTRL		0x40
#define  LN8411_LION_LOCK		0x00
#define  LN8411_LION_SW_OVERRIDE	0xaa
#define  LN8411_LION_EN_RESET		0xc6
#define LN8411_TEST_MODE_CTRL		0x56
#define  LN8411_SOFT_RESET_REQ		BIT(0)
#define LN8411_CFG_10			0x5a
#define LN8411_BC_STS_C			0x62
#define  LN8411_CHIP_REV		GENMASK(7, 4)
#define LN8411_ALARM_CTRL		0x74
#define LN8411_ADC_CFG_2		0x76
#define  LN8411_CLEAR_LATCHED_STS	BIT(7)
#define  LN8411_PAUSE_ADC_UPDATES	BIT(5)
#define LN8411_SC_DITHER_CTRL		0x78
#define LN8411_OVPGATE_CTRL_0		0x89
#define  LN8411_OVPFETDR_V_CFG		BIT(6)
#define LN8411_A1_2TO1_FIX		0x93
#define LN8411_SYS_STS			0x98
#define  LN8411_PMID_SWITCH_OK_STS	BIT(7)
#define  LN8411_INFET_OK_STS		BIT(6)
#define  LN8411_SWITCHING41_ACTIVE_STS	BIT(5)
#define  LN8411_SWITCHING21_ACTIVE_STS	BIT(3)
#define  LN8411_STANDBY_STS		BIT(1)
#define LN8411_SAFETY_STS		0x99
#define  LN8411_REV_IBUS_LATCHED	BIT(0)
#define LN8411_FAULT3_STS		0x9c
#define LN8411_MAX_REG			0xbe

/* ADC channels: a big-endian pair each from LN8411_IBUS_ADC1 */
enum ln8411_adc {
	LN8411_ADC_IBUS = 0,
	LN8411_ADC_VBUS = 1,
	LN8411_ADC_VOUT = 4,
	LN8411_ADC_VBAT = 5,
	LN8411_ADC_TDIE = 8,
};

#define LN8411_IBUS_STEP_UA		1563
#define LN8411_VBUS_STEP_UV		6250
#define LN8411_VBAT_STEP_UV		1250
/* half a degree, in tenths */
#define LN8411_TDIE_STEP_DECIC		5

/* VBAT_OVP: 4.45 V and 25 mV steps; Google's 4.525 V */
#define LN8411_VBAT_OVP_UV		4525000

/* USB PD PPS steps and the least current an APDO request can ask for */
#define LN8411_PPS_VOL_STEP		20000
#define LN8411_PPS_CUR_STEP		50000
#define LN8411_TA_MIN_CUR		1000000

/* Google's adapter walk */
#define LN8411_TA_VOL_PRE_OFFSET	500000
#define LN8411_TA_VOL_STEP_ADJ_CC	40000
#define LN8411_TA_VOL_STEP_PRE_CV	20000
#define LN8411_TA_CUR_MAX_OFFSET	200000
#define LN8411_IIN_ADC_OFFSET		20000
#define LN8411_IIN_CC_COMP_OFFSET	25000
#define LN8411_IIN_MAX_OFFSET		25000
#define LN8411_TA_IIN_OFFSET		100000
#define LN8411_IIN_CFG_STEP		100000
/* the most each ratio is asked for: 10.5 V x 2 and 11 V, 2.25 A and 2.6 A */
#define LN8411_TA_MAX_VOL_4TO1		21000000
#define LN8411_TA_MAX_VOL_2TO1		11000000
#define LN8411_TA_MAX_CUR_4TO1		2250000
#define LN8411_TA_MAX_CUR_2TO1		2600000
/* not worth a charge pump under these: the main charger does as well */
#define LN8411_APDO_MIN_CUR_4TO1	1500000
#define LN8411_APDO_MIN_CUR_2TO1	2000000

/* when to start, Google's zumapro limits (gcpm dc_limit-vbatt) */
#define LN8411_VBAT_START_MIN		3500000
#define LN8411_VBAT_START_MAX		4250000
/* after a handover, not again until the battery is under this */
#define LN8411_VBAT_RESTART		4000000
/* over the charge voltage by this: stop at once */
#define LN8411_VBAT_OVERSHOOT		50000
/* Google stops when cc_max falls under 1 A (dc_limit_cc_min) */
#define LN8411_CC_MIN			1000000
/* not past this on the die, in tenths of a degree */
#define LN8411_TDIE_MAX			900
/* the battery temperature window's hysteresis, tenths of a degree */
#define LN8411_TEMP_HYST		10

/* timers, ms */
#define LN8411_IDLE_T			10000
#define LN8411_PDMSG_WAIT_T		250
#define LN8411_TA_CONFIG_WAIT_T		1000
#define LN8411_ENABLE_DELAY_T		250
#define LN8411_UCP_RETRY_T		300
#define LN8411_CC_CHECK_T		5000
#define LN8411_CV_CHECK_T		5000
#define LN8411_RETRY_T			60000
/* a pump that will not switch at the preset: adapter steps to find its window */
#define LN8411_WINDOW_STEP		40000
#define LN8411_WINDOW_TRIES		15
/*
 * A PPS source drops the contract with a hard reset when no request comes
 * for tPPSTimeout (15 s; a Samsung adapter did it after 12.9 s) and mainline
 * TCPM sends none on its own: no step may leave more than this between two.
 */
#define LN8411_PPS_KEEPALIVE_T		7000
#define LN8411_MAX_FAILS		3
#define LN8411_MAX_UCP_RETRIES		10

#define LN8411_COOLING_STATES		8

enum ln8411_state {
	LN8411_IDLE,
	LN8411_CHECK_ACTIVE,
	LN8411_ADJUST_CC,
	LN8411_CC,
	LN8411_CV,
};

static const char * const ln8411_state_names[] = {
	[LN8411_IDLE] = "idle",
	[LN8411_CHECK_ACTIVE] = "check-active",
	[LN8411_ADJUST_CC] = "adjust-cc",
	[LN8411_CC] = "cc",
	[LN8411_CV] = "cv",
};

enum ln8411_inc {
	LN8411_INC_NONE,
	LN8411_INC_VOL,
	LN8411_INC_CUR,
};

/* how a session ended, for the next start */
enum ln8411_end {
	LN8411_END_NONE,
	LN8411_END_DONE,	/* handed over: wait for LN8411_VBAT_RESTART */
	LN8411_END_FAIL,	/* failed: wait LN8411_RETRY_T */
	LN8411_END_GIVEN_UP,	/* failed too often: wait for an unplug */
};

/* {register, value, mask}: mask 0 writes the whole register */
struct ln8411_reg_set {
	u8 reg;
	u8 val;
	u8 mask;
};

/* Google's per-mode protections for A1 and B0 silicon */
static const struct ln8411_reg_set ln8411_a1_2to1[] = {
	{ LN8411_VUSB_OVP, 0x81, 0xcf },	/* 12 V */
	{ LN8411_VWPC_OVP, 0x81, 0xcf },
	{ LN8411_CFG_10, 0x00, 0x01 },
	{ LN8411_IBUS_OCP, 0x04, 0x00 },	/* 3.5 A */
	{ LN8411_PMID2OUT_UVP, 0x04, 0x9f },	/* 10 % */
};

static const struct ln8411_reg_set ln8411_a1_4to1[] = {
	{ LN8411_VUSB_OVP, 0x8b, 0xcf },	/* 22 V */
	{ LN8411_VWPC_OVP, 0x8b, 0xcf },
	{ LN8411_CFG_10, 0x01, 0x01 },
	{ LN8411_IBUS_OCP, 0x0e, 0x00 },
	{ LN8411_PMID2OUT_UVP, 0x04, 0x9f },
};

static const struct ln8411_reg_set ln8411_b0_2to1[] = {
	{ LN8411_IBUS_UCP, 0x03, 0x03 },
	{ LN8411_VUSB_OVP, 0xa1, 0xcf },
	{ LN8411_VWPC_OVP, 0x81, 0xcf },
	{ LN8411_CFG_10, 0x00, 0x01 },
	{ LN8411_IBUS_OCP, 0x04, 0x00 },
};

static const struct ln8411_reg_set ln8411_b0_4to1[] = {
	{ LN8411_IBUS_UCP, 0x00, 0x03 },
	{ LN8411_VUSB_OVP, 0xab, 0xcf },
	{ LN8411_VWPC_OVP, 0x8b, 0xcf },
	{ LN8411_CFG_10, 0x01, 0x01 },
	{ LN8411_IBUS_OCP, 0x0e, 0x00 },
};

static bool auto_start;
module_param(auto_start, bool, 0444);
MODULE_PARM_DESC(auto_start,
		 "Start with charge_behaviour auto: direct charging allowed (default: inhibit)");

struct ln8411 {
	struct device *dev;
	struct regmap *map;
	struct power_supply *psy;
	/* the TCPM source supply (power-supplies), the main charger, the gauge */
	struct power_supply *pd;
	struct power_supply *main_chg;
	struct power_supply *fg;
	struct delayed_work work;
	/* the state below, and the chip */
	struct mutex lock;

	unsigned int chip_rev;
	bool si_fet_ovp_drive;
	bool hw_ready;

	/* configuration, uA and uV */
	int iin_cfg_max;
	int cc_max_cfg;
	int fv;
	int handover_ua;
	int temp_min;		/* tenths of a degree */
	int temp_max;

	/* control */
	int behaviour;
	int cc_limit;		/* constant_charge_current_max */
	unsigned long cool_state;

	/* session */
	enum ln8411_state state;
	enum ln8411_end end;
	unsigned long retry_at;
	int fails;
	int ucp_retries;
	int window_tries;
	bool dumped;
	int ratio;		/* 4 or 2 */
	int cc_max;
	int iin_cc;
	int iin_reg;
	int ta_vol;
	int ta_cur;
	int ta_max_vol;
	int ta_max_cur;
	int prev_iin;
	enum ln8411_inc prev_inc;
	unsigned long pd_sent;	/* jiffies of the last PPS request */
	bool pump_on;
	bool main_off;
	bool pps_on;
	/* going away: the work is not queued again */
	bool dead;
};

static void ln8411_kick(struct ln8411 *ln, unsigned int ms)
{
	if (!READ_ONCE(ln->dead))
		mod_delayed_work(system_freezable_wq, &ln->work,
				 msecs_to_jiffies(ms));
}

static void ln8411_queue(struct ln8411 *ln, unsigned int ms)
{
	if (!READ_ONCE(ln->dead))
		queue_delayed_work(system_freezable_wq, &ln->work,
				   msecs_to_jiffies(ms));
}

static bool ln8411_is_reg(struct device *dev, unsigned int reg)
{
	return reg <= LN8411_MAX_REG;
}

static const struct regmap_config ln8411_regmap = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = LN8411_MAX_REG,
	.readable_reg = ln8411_is_reg,
	.volatile_reg = ln8411_is_reg,
	.cache_type = REGCACHE_NONE,
};

static int ln8411_lion(struct ln8411 *ln, unsigned int key)
{
	return regmap_write(ln->map, LN8411_LION_CTRL, key);
}

/* Write a register set inside the unlocked private space. */
static int ln8411_write_set(struct ln8411 *ln, const struct ln8411_reg_set *set,
			    size_t n)
{
	int ret, ret2;
	size_t i;

	ret = ln8411_lion(ln, LN8411_LION_SW_OVERRIDE);
	if (ret)
		return ret;

	for (i = 0; i < n && !ret; i++) {
		if (set[i].mask)
			ret = regmap_update_bits(ln->map, set[i].reg,
						 set[i].mask, set[i].val);
		else
			ret = regmap_write(ln->map, set[i].reg, set[i].val);
	}

	ret2 = ln8411_lion(ln, LN8411_LION_LOCK);
	return ret ?: ret2;
}

/* The ADC values are latched while they are read, as Google's driver does. */
static int ln8411_read_adc(struct ln8411 *ln, enum ln8411_adc chan, int *val)
{
	unsigned int reg = LN8411_IBUS_ADC1 + 2 * chan;
	u8 raw[2];
	int ret, ret2;

	ret = ln8411_lion(ln, LN8411_LION_SW_OVERRIDE);
	if (ret)
		return ret;

	ret = regmap_set_bits(ln->map, LN8411_ADC_CFG_2,
			      LN8411_PAUSE_ADC_UPDATES);
	if (!ret) {
		ret = regmap_bulk_read(ln->map, reg, raw, sizeof(raw));
		ret2 = regmap_clear_bits(ln->map, LN8411_ADC_CFG_2,
					 LN8411_PAUSE_ADC_UPDATES);
		ret = ret ?: ret2;
	}

	ret2 = ln8411_lion(ln, LN8411_LION_LOCK);
	if (ret || ret2)
		return ret ?: ret2;

	*val = raw[0] << 8 | raw[1];
	switch (chan) {
	case LN8411_ADC_IBUS:
		*val *= LN8411_IBUS_STEP_UA;
		break;
	case LN8411_ADC_VBUS:
		*val *= LN8411_VBUS_STEP_UV;
		break;
	case LN8411_ADC_VOUT:
	case LN8411_ADC_VBAT:
		*val *= LN8411_VBAT_STEP_UV;
		break;
	case LN8411_ADC_TDIE:
		*val *= LN8411_TDIE_STEP_DECIC;
		break;
	}

	return 0;
}

static int ln8411_sys_sts(struct ln8411 *ln, unsigned int *val)
{
	int ret, i;

	/* reads as 0 for a moment around mode changes */
	for (i = 0; i < 10; i++) {
		ret = regmap_read(ln->map, LN8411_SYS_STS, val);
		if (!ret && *val)
			return 0;
		usleep_range(5000, 6000);
	}

	return ret;
}

/* Integration guide section 4: reset, then set up the chip for a start. */
static int ln8411_hw_init(struct ln8411 *ln)
{
	unsigned int done = 0;
	int ret, i;

	ln->hw_ready = false;

	ret = ln8411_lion(ln, LN8411_LION_EN_RESET);
	if (ret)
		return ret;
	ret = regmap_set_bits(ln->map, LN8411_TEST_MODE_CTRL,
			      LN8411_SOFT_RESET_REQ);
	if (ret)
		return ret;
	/* the reset relocks the private space */
	msleep(ln->chip_rev == 1 ? 150 : 50);

	ret = regmap_set_bits(ln->map, LN8411_CTRL4, LN8411_TSBAT_EN_PIN);
	if (ret)
		return ret;

	/* both input gates off, so no input is taken for the wrong one */
	ret = regmap_clear_bits(ln->map, LN8411_CTRL1,
				LN8411_OVPGATE_EN | LN8411_WPCGATE_EN);
	if (ret)
		return ret;

	/* 685 kHz, spread spectrum */
	ret = regmap_update_bits(ln->map, LN8411_CTRL2, 0xfe, 0x9a);
	if (ret)
		return ret;

	ret = ln8411_lion(ln, LN8411_LION_SW_OVERRIDE);
	if (ret)
		return ret;
	ret = regmap_write(ln->map, LN8411_SC_DITHER_CTRL, 0x7f);
	if (!ret)
		ret = regmap_set_bits(ln->map, LN8411_ADC_CFG_2,
				      LN8411_CLEAR_LATCHED_STS);
	/* the alarms are not used: the loops read the ADC */
	if (!ret)
		ret = regmap_clear_bits(ln->map, LN8411_ALARM_CTRL, 0x1c);
	/* the safety switch drive for a 10 V Si FET */
	if (!ret && ln->si_fet_ovp_drive)
		ret = regmap_set_bits(ln->map, LN8411_OVPGATE_CTRL_0,
				      LN8411_OVPFETDR_V_CFG);
	i = ln8411_lion(ln, LN8411_LION_LOCK);
	if (ret || i)
		return ret ?: i;

	ret = regmap_clear_bits(ln->map, LN8411_VBAT_OVP, LN8411_VBAT_OVP_MASK);
	if (!ret)
		ret = regmap_update_bits(ln->map, LN8411_VBAT_OVP,
					 LN8411_VBAT_OVP_CFG,
					 (LN8411_VBAT_OVP_UV - 4450000) / 25000);
	if (!ret)
		ret = regmap_write(ln->map, LN8411_IBUS_UCP, 0x10);
	/* PMID2OUT OVP: 13 % on A1, 16 % from B0 */
	if (!ret)
		ret = regmap_update_bits(ln->map, LN8411_PMID2OUT_OVP, 0x9f,
					 ln->chip_rev == 1 ? 0x4 : 0x5);
	if (ret)
		return ret;

	/* clear the interrupt flags */
	ret = regmap_set_bits(ln->map, LN8411_INT_MASK_2,
			      LN8411_PAUSE_INT_UPDATE);
	if (!ret)
		ret = regmap_set_bits(ln->map, LN8411_INT_MASK_2,
				      LN8411_CLEAR_INT);
	usleep_range(5000, 6000);
	if (!ret)
		ret = regmap_clear_bits(ln->map, LN8411_INT_MASK_2,
					LN8411_CLEAR_INT);
	if (!ret)
		ret = regmap_clear_bits(ln->map, LN8411_INT_MASK_2,
					LN8411_PAUSE_INT_UPDATE);
	if (ret)
		return ret;

	/* the ADC: IBUS, VBUS, VOUT, VBAT and TDIE */
	ret = regmap_write(ln->map, LN8411_ADC_FN_DISABLE1,
			   LN8411_VUSB_ADC_DIS | LN8411_VWPC_ADC_DIS |
			   LN8411_IBAT_ADC_DIS | LN8411_TSBAT_ADC_DIS);
	if (!ret)
		ret = regmap_set_bits(ln->map, LN8411_ADC_CTRL2, 0xc0);
	if (!ret)
		ret = regmap_update_bits(ln->map, LN8411_ADC_CTRL, 0xc9,
					 LN8411_ADC_EN);
	if (ret)
		return ret;

	for (i = 0; i < 400; i++) {
		usleep_range(10000, 11000);
		ret = regmap_read(ln->map, LN8411_COMP_FLAG1, &done);
		if (ret)
			return ret;
		if (done & LN8411_ADC_DONE_FLAG)
			break;
	}
	if (!(done & LN8411_ADC_DONE_FLAG)) {
		dev_err(ln->dev, "the ADC did not start\n");
		return -ETIMEDOUT;
	}

	ln->hw_ready = true;
	return 0;
}

/* Integration guide section 5.4: the switches off, then the bypass. */
static int ln8411_pump_off(struct ln8411 *ln)
{
	int ret;

	ret = regmap_clear_bits(ln->map, LN8411_CTRL1, LN8411_CP_EN);
	if (ret)
		return ret;
	msleep(60);
	return regmap_clear_bits(ln->map, LN8411_CTRL1, LN8411_QB_EN);
}

static int ln8411_pump_on(struct ln8411 *ln)
{
	int ret;

	ret = regmap_set_bits(ln->map, LN8411_CTRL1, LN8411_QB_EN);
	if (ret)
		return ret;
	msleep(30);
	return regmap_set_bits(ln->map, LN8411_CTRL1, LN8411_CP_EN);
}

/* 0 when the pump switches at the session's ratio, -EAGAIN on a UCP latch */
static int ln8411_check_active(struct ln8411 *ln)
{
	unsigned int sts, safety, want;
	int ret;

	ret = ln8411_sys_sts(ln, &sts);
	if (ret)
		return ret;

	want = LN8411_PMID_SWITCH_OK_STS | LN8411_INFET_OK_STS |
	       (ln->ratio == 4 ? LN8411_SWITCHING41_ACTIVE_STS :
				 LN8411_SWITCHING21_ACTIVE_STS);
	if (sts == want)
		return 0;

	ret = regmap_read(ln->map, LN8411_SAFETY_STS, &safety);
	if (ret)
		return ret;

	dev_warn(ln->dev, "not switching: SYS_STS %#04x SAFETY_STS %#04x\n",
		 sts, safety);
	if ((sts & LN8411_STANDBY_STS) && (safety & LN8411_REV_IBUS_LATCHED))
		return -EAGAIN;
	return -EIO;
}

static int ln8411_pd_request(struct ln8411 *ln);

/*
 * Everything a start that failed can be judged by, once a session, in the
 * shape of Google's dump_all_regs(): 0x00-0x9c, 0xbc-0xbe and the ADC.
 */
static void ln8411_dump(struct ln8411 *ln, const char *why)
{
	u8 regs[0x9d], hi[3];
	int vbus = 0, vout = 0, vbat = 0, i;

	if (ln->dumped)
		return;
	ln->dumped = true;

	ln8411_read_adc(ln, LN8411_ADC_VBUS, &vbus);
	ln8411_read_adc(ln, LN8411_ADC_VOUT, &vout);
	ln8411_read_adc(ln, LN8411_ADC_VBAT, &vbat);
	dev_info(ln->dev, "register dump (%s): VBUS %d mV VOUT %d mV VBAT %d mV\n",
		 why, vbus / 1000, vout / 1000, vbat / 1000);
	if (regmap_bulk_read(ln->map, 0, regs, sizeof(regs)) ||
	    regmap_bulk_read(ln->map, 0xbc, hi, sizeof(hi)))
		return;
	for (i = 0; i < sizeof(regs); i += 16)
		dev_info(ln->dev, "%02x: %*ph\n", i,
			 (int)min_t(size_t, 16, sizeof(regs) - i), &regs[i]);
	dev_info(ln->dev, "bc: %*ph\n", (int)sizeof(hi), hi);
}

/*
 * The pump stays in standby, with no fault, while VBUS is outside the window
 * it starts in (CONVERTER VBUS_ERRORHI/LO). Google's preset, ratio x VBAT +
 * 0.5 V, is 3 % over 4:1 but 6 % over 2:1. Step the adapter towards the
 * window and turn the pump over. 0: not that, so the start has failed.
 */
static int ln8411_start_window(struct ln8411 *ln)
{
	unsigned int conv;
	int vbat, ta_vol, ret;

	ret = regmap_read(ln->map, LN8411_CONVERTER, &conv);
	if (ret)
		return ret;
	if (!(conv & (LN8411_VBUS_ERRORHI_STAT | LN8411_VBUS_ERRORLO_STAT)) ||
	    ln->window_tries <= 0)
		return 0;
	ret = ln8411_read_adc(ln, LN8411_ADC_VBAT, &vbat);
	if (ret)
		return ret;

	ta_vol = ln->ta_vol + (conv & LN8411_VBUS_ERRORHI_STAT ?
			       -LN8411_WINDOW_STEP : LN8411_WINDOW_STEP);
	if (ta_vol < ln->ratio * vbat || ta_vol > ln->ta_max_vol)
		return 0;
	ln->window_tries--;
	dev_info(ln->dev, "start window: CONVERTER %#04x, VBAT %d mV, adapter %d -> %d mV\n",
		 conv, vbat / 1000, ln->ta_vol / 1000, ta_vol / 1000);

	ret = ln8411_pump_off(ln);
	if (ret)
		return ret;
	ln->ta_vol = ta_vol;
	ret = ln8411_pd_request(ln);
	if (ret)
		return ret;
	ret = ln8411_pump_on(ln);
	if (ret)
		return ret;
	return LN8411_ENABLE_DELAY_T;
}

/* PPS requests ------------------------------------------------------------ */

static int ln8411_pd_get(struct ln8411 *ln, enum power_supply_property psp,
			 int *val)
{
	union power_supply_propval pv;
	int ret;

	ret = power_supply_get_property(ln->pd, psp, &pv);
	if (!ret)
		*val = pv.intval;
	return ret;
}

static int ln8411_pd_set(struct ln8411 *ln, enum power_supply_property psp,
			 int val)
{
	union power_supply_propval pv = { .intval = val };
	int ret;

	ret = power_supply_set_property(ln->pd, psp, &pv);
	if (!ret)
		ln->pd_sent = jiffies;
	return ret;
}

/*
 * The PPS keepalive: the same request again when the next step would come
 * later than LN8411_PPS_KEEPALIVE_T after the last one.
 */
static int ln8411_pd_keepalive(struct ln8411 *ln, int next)
{
	unsigned long due = ln->pd_sent +
		msecs_to_jiffies(max(LN8411_PPS_KEEPALIVE_T - next, 0));

	if (time_before(jiffies, due))
		return 0;
	return ln8411_pd_set(ln, POWER_SUPPLY_PROP_VOLTAGE_NOW, ln->ta_vol);
}

/* 1 fixed, 2 PPS (TCPM_PSY_FIXED_ONLINE, TCPM_PSY_PPS_ONLINE) */
#define LN8411_PD_FIXED			1
#define LN8411_PD_PPS			2

/* Read back the contract TCPM made, and the APDO's limits. */
static int ln8411_pd_sync(struct ln8411 *ln)
{
	int max_vol, max_cur, cur;
	int ret;

	ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_VOLTAGE_MAX, &max_vol);
	if (!ret)
		ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_CURRENT_MAX, &max_cur);
	if (!ret)
		ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_CURRENT_NOW, &cur);
	if (ret)
		return ret;

	ln->ta_max_vol = min(max_vol, ln->ratio == 4 ? LN8411_TA_MAX_VOL_4TO1 :
						       LN8411_TA_MAX_VOL_2TO1);
	ln->ta_max_vol = rounddown(ln->ta_max_vol, LN8411_PPS_VOL_STEP);
	ln->ta_max_cur = min3(max_cur, ln->iin_cc + LN8411_TA_CUR_MAX_OFFSET,
			      ln->ratio == 4 ? LN8411_TA_MAX_CUR_4TO1 :
					       LN8411_TA_MAX_CUR_2TO1);
	ln->ta_max_cur = rounddown(ln->ta_max_cur, LN8411_PPS_CUR_STEP);
	/* a new APDO can have lowered the current */
	ln->ta_cur = cur;
	return 0;
}

/* Ask the adapter for ->ta_vol and ->ta_cur, rounded to the PPS steps. */
static int ln8411_pd_request(struct ln8411 *ln)
{
	int vol, cur, ret;

	ln->ta_vol = clamp(rounddown(ln->ta_vol, LN8411_PPS_VOL_STEP), 0,
			   ln->ta_max_vol);
	ln->ta_cur = clamp(rounddown(ln->ta_cur, LN8411_PPS_CUR_STEP),
			   LN8411_TA_MIN_CUR,
			   max(ln->ta_max_cur, LN8411_TA_MIN_CUR));

	ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_VOLTAGE_NOW, &vol);
	if (!ret)
		ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_CURRENT_NOW, &cur);
	if (ret)
		return ret;

	dev_dbg(ln->dev, "request %d uV %d uA (was %d uV %d uA)\n",
		ln->ta_vol, ln->ta_cur, vol, cur);

	/* down: current first; up: voltage first */
	if (ln->ta_cur < cur) {
		ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_CURRENT_NOW,
				    ln->ta_cur);
		cur = ln->ta_cur;
		if (ret)
			return ret;
	}
	if (ln->ta_vol != vol) {
		ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_VOLTAGE_NOW,
				    ln->ta_vol);
		if (ret)
			return ret;
	}
	if (ln->ta_cur != cur) {
		ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_CURRENT_NOW,
				    ln->ta_cur);
		if (ret)
			return ret;
	}

	return ln8411_pd_sync(ln);
}

/* Limits ------------------------------------------------------------------ */

static int ln8411_fg_get(struct ln8411 *ln, enum power_supply_property psp,
			 int *val)
{
	union power_supply_propval pv;
	int ret;

	ret = power_supply_get_property(ln->fg, psp, &pv);
	if (!ret)
		*val = pv.intval;
	return ret;
}

/* The battery current asked for now: configuration, user and cooling. */
static int ln8411_cc_max(struct ln8411 *ln)
{
	int cc = min(ln->cc_max_cfg, ln->cc_limit);

	return cc - cc * (int)ln->cool_state / LN8411_COOLING_STATES;
}

/* Google's input current for a battery current: cc_max / ratio + 25 mA */
static void ln8411_set_iin(struct ln8411 *ln)
{
	ln->cc_max = ln8411_cc_max(ln);
	ln->iin_cc = min(ln->iin_cfg_max,
			 ln->cc_max / ln->ratio + LN8411_IIN_MAX_OFFSET);
	ln->iin_cc = rounddown(ln->iin_cc, LN8411_PPS_CUR_STEP);
	/* the IIN loop threshold: a step over iin_cc + 50 mA, rounded */
	ln->iin_reg = ((ln->iin_cc + LN8411_PPS_CUR_STEP) /
		       LN8411_IIN_CFG_STEP + 1) * LN8411_IIN_CFG_STEP;
}

/* Is the battery inside its temperature window? With hysteresis if so. */
static int ln8411_temp_ok(struct ln8411 *ln, bool running)
{
	int temp, ret, hyst = running ? 0 : LN8411_TEMP_HYST;

	ret = ln8411_fg_get(ln, POWER_SUPPLY_PROP_TEMP, &temp);
	if (ret)
		return ret;

	return temp >= ln->temp_min + hyst && temp <= ln->temp_max - hyst;
}

/* Session ----------------------------------------------------------------- */

static int ln8411_main_charger(struct ln8411 *ln, bool off)
{
	union power_supply_propval pv = {
		.intval = off ? POWER_SUPPLY_CHARGE_BEHAVIOUR_FORCE_DISCHARGE :
				POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO,
	};
	int ret;

	ret = power_supply_set_property(ln->main_chg,
					POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR, &pv);
	if (!ret)
		ln->main_off = off;
	return ret;
}

static void ln8411_set_state(struct ln8411 *ln, enum ln8411_state state)
{
	if (ln->state == state)
		return;
	dev_info(ln->dev, "%s -> %s: ratio %d:1, adapter %d mV %d mA, iin_cc %d mA, cc_max %d mA\n",
		 ln8411_state_names[ln->state], ln8411_state_names[state],
		 ln->ratio, ln->ta_vol / 1000, ln->ta_cur / 1000,
		 ln->iin_cc / 1000, ln->cc_max / 1000);
	ln->state = state;
	power_supply_changed(ln->psy);
}

/*
 * Stop and hand back to the main charger: the pump off and the chip reset,
 * the adapter back on a fixed PDO, then the main charger's input on. A
 * failed step does not stop the next one.
 */
static void ln8411_stop(struct ln8411 *ln, enum ln8411_end end,
			const char *why)
{
	int online = 0, ret;

	if (ln->state != LN8411_IDLE || ln->pps_on || ln->main_off)
		dev_info(ln->dev, "stop (%s)\n", why);

	if (ln->pump_on) {
		ret = ln8411_pump_off(ln);
		if (ret)
			dev_err(ln->dev, "failed to stop the pump: %d\n", ret);
		ln->pump_on = false;
	}
	ret = ln8411_hw_init(ln);
	if (ret)
		dev_err(ln->dev, "failed to reset the chip: %d\n", ret);

	if (ln->pps_on) {
		if (!ln8411_pd_get(ln, POWER_SUPPLY_PROP_ONLINE, &online) &&
		    online == LN8411_PD_PPS) {
			ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_ONLINE,
					    LN8411_PD_FIXED);
			if (ret)
				dev_err(ln->dev,
					"failed to go back to a fixed PDO: %d\n",
					ret);
		}
		ln->pps_on = false;
	}

	if (ln->main_off) {
		ret = ln8411_main_charger(ln, false);
		if (ret)
			dev_err(ln->dev,
				"failed to give the main charger its input back: %d\n",
				ret);
	}

	if (end == LN8411_END_FAIL) {
		ln->fails++;
		if (ln->fails >= LN8411_MAX_FAILS) {
			dev_warn(ln->dev, "failed %d times: not again until an unplug\n",
				 ln->fails);
			end = LN8411_END_GIVEN_UP;
		}
		ln->retry_at = jiffies + msecs_to_jiffies(LN8411_RETRY_T);
	}
	if (end != LN8411_END_NONE)
		ln->end = end;

	pm_relax(ln->dev);
	ln8411_set_state(ln, LN8411_IDLE);
}

/* Should a session start? 0 if so, else why not (for the log). */
static const char *ln8411_why_not(struct ln8411 *ln, int vbat)
{
	int online, type, ret;

	if (ln->behaviour != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO)
		return "inhibited";
	if (ln8411_pd_get(ln, POWER_SUPPLY_PROP_ONLINE, &online) || !online)
		return "no adapter";
	if (ln8411_pd_get(ln, POWER_SUPPLY_PROP_USB_TYPE, &type) ||
	    type != POWER_SUPPLY_USB_TYPE_PD_PPS)
		return "no PPS";
	if (ln->end == LN8411_END_GIVEN_UP)
		return "given up";
	if (ln->end == LN8411_END_FAIL && time_before(jiffies, ln->retry_at))
		return "waiting to retry";
	if (vbat < LN8411_VBAT_START_MIN || vbat > LN8411_VBAT_START_MAX)
		return "battery voltage";
	if (ln->end == LN8411_END_DONE && vbat > LN8411_VBAT_RESTART)
		return "handed over";
	ret = ln8411_temp_ok(ln, false);
	if (ret <= 0)
		return "battery temperature";
	if (ln8411_cc_max(ln) < LN8411_CC_MIN)
		return "charge current limit";
	return NULL;
}

/* Try one ratio: its preset voltage, then the APDO's current. */
static int ln8411_try_ratio(struct ln8411 *ln, int ratio, int vbat)
{
	int apdo_cur, ret;

	ln->ratio = ratio;
	ln8411_set_iin(ln);
	/* the limits until the APDO is known */
	ln->ta_max_vol = ratio == 4 ? LN8411_TA_MAX_VOL_4TO1 :
				      LN8411_TA_MAX_VOL_2TO1;
	ln->ta_max_cur = ln->iin_cc + LN8411_TA_CUR_MAX_OFFSET;
	/* Google's preset: ratio x VBAT + 0.5 V */
	ln->ta_vol = ratio * vbat + LN8411_TA_VOL_PRE_OFFSET;
	ln->ta_vol = roundup(ln->ta_vol, LN8411_PPS_VOL_STEP);

	/* TCPM picks the APDO that covers the voltage, or fails */
	ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_VOLTAGE_NOW, ln->ta_vol);
	if (ret)
		return ret;
	ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_CURRENT_MAX, &apdo_cur);
	if (ret)
		return ret;
	if (apdo_cur < (ratio == 4 ? LN8411_APDO_MIN_CUR_4TO1 :
				     LN8411_APDO_MIN_CUR_2TO1))
		return -ENOSPC;
	ret = ln8411_pd_sync(ln);
	if (ret)
		return ret;

	ln->ta_cur = min(ln->ta_max_cur, ln->iin_cc + LN8411_TA_CUR_MAX_OFFSET);
	return ln8411_pd_request(ln);
}

static const struct ln8411_reg_set *ln8411_mode_set(struct ln8411 *ln,
						    size_t *n)
{
	if (ln->chip_rev == 1) {
		*n = ln->ratio == 4 ? ARRAY_SIZE(ln8411_a1_4to1) :
				      ARRAY_SIZE(ln8411_a1_2to1);
		return ln->ratio == 4 ? ln8411_a1_4to1 : ln8411_a1_2to1;
	}
	*n = ln->ratio == 4 ? ARRAY_SIZE(ln8411_b0_4to1) :
			      ARRAY_SIZE(ln8411_b0_2to1);
	return ln->ratio == 4 ? ln8411_b0_4to1 : ln8411_b0_2to1;
}

/*
 * Integration guide sections 5.1-5.3: the chip set for the ratio with the
 * USB input gate on, the main charger's input off, the adapter on PPS at
 * the preset voltage, then the pump on.
 */
static int ln8411_start(struct ln8411 *ln, int vbat)
{
	const struct ln8411_reg_set *set;
	unsigned int val;
	int adc_vbat;
	size_t n;
	int ret;

	if (!ln->hw_ready) {
		ret = ln8411_hw_init(ln);
		if (ret)
			return ret;
	}

	/* validity checks before a start: all off, the ADC on */
	ret = regmap_read(ln->map, LN8411_CTRL1, &val);
	if (ret || val) {
		dev_warn(ln->dev, "CTRL1 is %#04x before a start\n", val);
		return ret ?: -EIO;
	}
	ret = regmap_read(ln->map, LN8411_ADC_CTRL, &val);
	if (ret || !(val & LN8411_ADC_EN))
		return ret ?: -EIO;

	pm_stay_awake(ln->dev);
	ln->prev_iin = 0;
	ln->prev_inc = LN8411_INC_NONE;
	ln->ucp_retries = LN8411_MAX_UCP_RETRIES;
	ln->window_tries = LN8411_WINDOW_TRIES;
	ln->dumped = false;

	/* Google presets from the pump's own VBAT ADC; the gauge if it fails */
	ret = ln8411_read_adc(ln, LN8411_ADC_VBAT, &adc_vbat);
	if (!ret && adc_vbat > LN8411_VBAT_START_MIN &&
	    adc_vbat < LN8411_VBAT_OVP_UV) {
		dev_info(ln->dev, "VBAT %d mV (gauge %d mV)\n",
			 adc_vbat / 1000, vbat / 1000);
		vbat = adc_vbat;
	}

	ret = ln8411_pd_set(ln, POWER_SUPPLY_PROP_ONLINE, LN8411_PD_PPS);
	if (ret) {
		dev_warn(ln->dev, "the adapter took no PPS contract: %d\n", ret);
		return ret;
	}
	ln->pps_on = true;

	/* the pump will carry VBUS from here: the main charger off first */
	ret = ln8411_main_charger(ln, true);
	if (ret) {
		dev_err(ln->dev, "failed to turn the main charger's input off: %d\n",
			ret);
		return ret;
	}

	ret = ln8411_try_ratio(ln, 4, vbat);
	if (ret) {
		dev_info(ln->dev, "no APDO for 4:1 (%d), trying 2:1\n", ret);
		ret = ln8411_try_ratio(ln, 2, vbat);
		if (ret) {
			dev_info(ln->dev, "no APDO for 2:1 either (%d)\n", ret);
			return ret;
		}
	}

	ret = regmap_update_bits(ln->map, LN8411_CTRL4, LN8411_MODE,
				 ln->ratio == 4 ? LN8411_MODE_FWD4TO1 :
						  LN8411_MODE_FWD2TO1);
	if (ret)
		return ret;
	/* Google's A1 workaround for 2:1 */
	if (ln->ratio == 2 && ln->chip_rev == 1) {
		static const struct ln8411_reg_set fix[] = {
			{ LN8411_A1_2TO1_FIX, 0x02, 0x02 },
		};

		ret = ln8411_write_set(ln, fix, ARRAY_SIZE(fix));
		if (ret)
			return ret;
	}
	set = ln8411_mode_set(ln, &n);
	ret = ln8411_write_set(ln, set, n);
	if (ret)
		return ret;

	ret = regmap_write(ln->map, LN8411_CTRL1, LN8411_OVPGATE_EN);
	if (ret)
		return ret;

	/* the adapter settles at the preset voltage */
	msleep(LN8411_TA_CONFIG_WAIT_T);

	ret = regmap_read(ln->map, LN8411_INT_STAT, &val);
	if (ret)
		return ret;
	if (!(val & (LN8411_VUSB_INSERT_STAT | LN8411_VWPC_INSERT_STAT))) {
		dev_warn(ln->dev, "no input seen at the pump\n");
		return -ENODEV;
	}
	ret = ln8411_sys_sts(ln, &val);
	if (ret)
		return ret;
	if (!(val & LN8411_STANDBY_STS)) {
		dev_warn(ln->dev, "not in standby before a start: SYS_STS %#04x\n",
			 val);
		return -EIO;
	}

	ret = ln8411_pump_on(ln);
	if (ret)
		return ret;
	ln->pump_on = true;

	ln->end = LN8411_END_NONE;
	ln8411_set_state(ln, LN8411_CHECK_ACTIVE);
	return 0;
}

/* The loops ---------------------------------------------------------------- */

enum ln8411_loop {
	LN8411_LOOP_NONE,
	LN8411_LOOP_IIN,
	LN8411_LOOP_VFLT,
};

static int ln8411_loop(struct ln8411 *ln, int iin, int vbat)
{
	if (iin >= ln->iin_reg)
		return LN8411_LOOP_IIN;
	if (vbat >= ln->fv)
		return LN8411_LOOP_VFLT;
	return LN8411_LOOP_NONE;
}

static bool ln8411_can_inc_cur(struct ln8411 *ln)
{
	return ln->ta_cur + LN8411_PPS_CUR_STEP <
	       min(ln->ta_max_cur, ln->iin_cc + LN8411_TA_CUR_MAX_OFFSET);
}

/* Over the input limit: less current, or less voltage at the least current */
static void ln8411_back_off(struct ln8411 *ln)
{
	if (ln->ta_cur > LN8411_TA_MIN_CUR)
		ln->ta_cur -= LN8411_PPS_CUR_STEP;
	else
		ln->ta_vol -= LN8411_PPS_VOL_STEP;
}

/* Returns the next delay, ms: after a request, LN8411_PDMSG_WAIT_T. */
static int ln8411_adjust_cc(struct ln8411 *ln, int iin, int vbat)
{
	const int step = LN8411_TA_VOL_STEP_ADJ_CC * ln->ratio / 2;

	switch (ln8411_loop(ln, iin, vbat)) {
	case LN8411_LOOP_IIN:
		ln8411_back_off(ln);
		ln->prev_inc = LN8411_INC_NONE;
		ln8411_set_state(ln, LN8411_CC);
		return 0;
	case LN8411_LOOP_VFLT:
		ln->prev_inc = LN8411_INC_NONE;
		ln8411_set_state(ln, LN8411_CV);
		return -1;
	}

	if (iin > ln->iin_cc - LN8411_IIN_ADC_OFFSET ||
	    ln->ta_vol >= ln->ta_max_vol) {
		/* there, or as far as the voltage goes */
		ln->prev_inc = LN8411_INC_NONE;
		ln8411_set_state(ln, LN8411_CC);
		return -1;
	}

	if (iin < ln->iin_cc - LN8411_TA_IIN_OFFSET ||
	    iin > ln->prev_iin + LN8411_IIN_ADC_OFFSET ||
	    ln->prev_inc == LN8411_INC_CUR) {
		/* the voltage is still what holds the current back */
		ln->ta_vol = min(ln->ta_vol + step, ln->ta_max_vol);
		ln->prev_inc = LN8411_INC_VOL;
		return 0;
	}

	if (!ln8411_can_inc_cur(ln)) {
		ln->prev_inc = LN8411_INC_NONE;
		ln8411_set_state(ln, LN8411_CC);
		return -1;
	}

	/* the adapter's tolerance: a little more current */
	ln->ta_cur = min(ln->ta_cur + LN8411_PPS_CUR_STEP, ln->ta_max_cur);
	ln->prev_inc = LN8411_INC_CUR;
	return 0;
}

/* Google's ln8411_set_ta_current_comp(): hold IIN at iin_cc. */
static int ln8411_cc_comp(struct ln8411 *ln, int iin)
{
	const int high = ln->iin_cc + LN8411_IIN_CC_COMP_OFFSET;
	const int low = ln->iin_cc - LN8411_IIN_CC_COMP_OFFSET;

	if (iin > high) {
		if (ln->ta_cur > ln->iin_cc ||
		    iin >= ln->prev_iin - LN8411_IIN_ADC_OFFSET)
			/* the adapter limits current: lower it */
			ln->ta_cur -= LN8411_PPS_CUR_STEP;
		else
			/* the adapter is in CV: lower the voltage */
			ln->ta_vol -= LN8411_PPS_VOL_STEP;
		return 0;
	}

	if (iin >= low) {
		ln->prev_inc = LN8411_INC_NONE;
		return LN8411_CC_CHECK_T;
	}

	if (iin > ln->prev_iin + LN8411_IIN_ADC_OFFSET) {
		/* the current follows the voltage: more of it, then current */
		if (ln->ta_vol < ln->ta_max_vol)
			goto inc_vol;
		if (ln8411_can_inc_cur(ln))
			goto inc_cur;
	} else if (ln->prev_inc == LN8411_INC_VOL) {
		/* more voltage did nothing: more current, then voltage */
		if (ln8411_can_inc_cur(ln))
			goto inc_cur;
		if (ln->ta_vol < ln->ta_max_vol)
			goto inc_vol;
	} else if (ln->ta_vol >= ln->ta_max_vol) {
		if (ln8411_can_inc_cur(ln))
			goto inc_cur;
	} else {
		goto inc_vol;
	}

	/* the adapter gives what it can */
	return LN8411_CC_CHECK_T;

inc_vol:
	ln->ta_vol += LN8411_PPS_VOL_STEP;
	ln->prev_inc = LN8411_INC_VOL;
	return 0;
inc_cur:
	ln->ta_cur += LN8411_PPS_CUR_STEP;
	ln->prev_inc = LN8411_INC_CUR;
	return 0;
}

static int ln8411_cc(struct ln8411 *ln, int iin, int vbat)
{
	switch (ln8411_loop(ln, iin, vbat)) {
	case LN8411_LOOP_IIN:
		ln8411_back_off(ln);
		return 0;
	case LN8411_LOOP_VFLT:
		ln8411_set_state(ln, LN8411_CV);
		return -1;
	}

	if (ln->ta_cur <= LN8411_TA_MIN_CUR) {
		/* at the least current the voltage sets the input current */
		if (iin > ln->iin_cc + LN8411_IIN_CC_COMP_OFFSET) {
			ln->ta_vol -= LN8411_PPS_VOL_STEP;
			return 0;
		}
		if (iin < ln->iin_cc - LN8411_IIN_CC_COMP_OFFSET &&
		    ln->ta_vol < ln->ta_max_vol) {
			ln->ta_vol += LN8411_PPS_VOL_STEP;
			return 0;
		}
		return LN8411_CC_CHECK_T;
	}

	return ln8411_cc_comp(ln, iin);
}

static int ln8411_cv(struct ln8411 *ln, int iin, int vbat)
{
	switch (ln8411_loop(ln, iin, vbat)) {
	case LN8411_LOOP_IIN:
		ln8411_back_off(ln);
		return 0;
	case LN8411_LOOP_VFLT:
		ln->ta_vol -= LN8411_TA_VOL_STEP_PRE_CV * ln->ratio / 2;
		return 0;
	}

	return LN8411_CV_CHECK_T;
}

/* One step of a session; the caller stops it on an error. */
static int ln8411_step(struct ln8411 *ln, const char **why)
{
	int iin, vbat, tdie, next, ret;

	ret = ln8411_pd_get(ln, POWER_SUPPLY_PROP_ONLINE, &next);
	if (ret || next != LN8411_PD_PPS) {
		*why = "the adapter left PPS";
		return -ENODEV;
	}

	ret = ln8411_check_active(ln);
	if (ret == -EAGAIN && ln->ucp_retries > 0) {
		/* Google retries an IBUS UCP by turning the pump over */
		ln->ucp_retries--;
		ret = ln8411_pump_off(ln);
		if (!ret)
			ret = ln8411_pump_on(ln);
		if (!ret)
			return LN8411_UCP_RETRY_T;
	}
	if (ret == -EIO && ln->state == LN8411_CHECK_ACTIVE) {
		next = ln8411_start_window(ln);
		if (next)
			return next;
	}
	if (ret) {
		ln8411_dump(ln, "not switching");
		*why = "the pump is not switching";
		return ret;
	}

	ret = ln8411_read_adc(ln, LN8411_ADC_IBUS, &iin);
	if (!ret)
		ret = ln8411_read_adc(ln, LN8411_ADC_VBAT, &vbat);
	if (!ret)
		ret = ln8411_read_adc(ln, LN8411_ADC_TDIE, &tdie);
	if (ret) {
		*why = "the ADC";
		return ret;
	}

	if (vbat > ln->fv + LN8411_VBAT_OVERSHOOT) {
		*why = "the battery is over its charge voltage";
		return -ERANGE;
	}
	if (tdie > LN8411_TDIE_MAX) {
		*why = "the chip is too hot";
		return -ERANGE;
	}
	ret = ln8411_temp_ok(ln, true);
	if (ret <= 0) {
		*why = "the battery temperature";
		return ret ?: -ERANGE;
	}

	/* new limits from the user or cooling come in at every step */
	ln8411_set_iin(ln);
	if (ln->cc_max < LN8411_CC_MIN) {
		*why = "the charge current limit";
		return -ERANGE;
	}
	ln->ta_max_cur = min(ln->ta_max_cur,
			     ln->iin_cc + LN8411_TA_CUR_MAX_OFFSET);

	dev_dbg(ln->dev, "%s: iin %d vbat %d tdie %d adapter %d/%d uV %d/%d uA iin_cc %d\n",
		ln8411_state_names[ln->state], iin, vbat, tdie, ln->ta_vol,
		ln->ta_max_vol, ln->ta_cur, ln->ta_max_cur, ln->iin_cc);

	switch (ln->state) {
	case LN8411_CHECK_ACTIVE:
		ln->ucp_retries = LN8411_MAX_UCP_RETRIES;
		ln8411_set_state(ln, LN8411_ADJUST_CC);
		next = ln8411_adjust_cc(ln, iin, vbat);
		break;
	case LN8411_ADJUST_CC:
		next = ln8411_adjust_cc(ln, iin, vbat);
		break;
	case LN8411_CC:
		next = ln8411_cc(ln, iin, vbat);
		break;
	case LN8411_CV:
		if (iin * ln->ratio < ln->handover_ua) {
			*why = "handover: the battery current fell in CV";
			return 1;
		}
		next = ln8411_cv(ln, iin, vbat);
		break;
	default:
		return -EINVAL;
	}

	ln->prev_iin = iin;

	/* a state change wants a look at once */
	if (next < 0)
		return 1;
	if (next) {
		ret = ln8411_pd_keepalive(ln, next);
		if (ret) {
			*why = "the PPS keepalive failed";
			return ret;
		}
		return next;
	}

	ret = ln8411_pd_request(ln);
	if (ret) {
		*why = "a PPS request failed";
		return ret;
	}
	return LN8411_PDMSG_WAIT_T;
}

static void ln8411_work(struct work_struct *work)
{
	struct ln8411 *ln = container_of(to_delayed_work(work), struct ln8411,
					 work);
	const char *why = NULL;
	int online = 0, vbat, next, ret;

	guard(mutex)(&ln->lock);

	if (ln->state == LN8411_IDLE) {
		/* an unplug forgets past failures and handovers */
		if (ln8411_pd_get(ln, POWER_SUPPLY_PROP_ONLINE, &online) ||
		    !online) {
			ln->end = LN8411_END_NONE;
			ln->fails = 0;
		}
		/* a session cut short: make sure everything is back */
		if (ln->pps_on || ln->main_off || ln->pump_on)
			ln8411_stop(ln, LN8411_END_NONE, "leftover");

		ret = ln8411_fg_get(ln, POWER_SUPPLY_PROP_VOLTAGE_NOW, &vbat);
		if (ret)
			why = "no battery voltage";
		else
			why = ln8411_why_not(ln, vbat);
		if (why) {
			dev_dbg(ln->dev, "not starting: %s\n", why);
			ln8411_queue(ln, LN8411_IDLE_T);
			return;
		}

		dev_info(ln->dev, "starting at %d mV, cc_max %d mA\n",
			 vbat / 1000, ln8411_cc_max(ln) / 1000);
		ret = ln8411_start(ln, vbat);
		if (ret) {
			ln8411_stop(ln, LN8411_END_FAIL, "failed to start");
			ln8411_queue(ln, LN8411_IDLE_T);
			return;
		}
		/*
		 * The contract changes during the start kicked the work already
		 * (external_power_changed while IDLE): push it back, so the pump
		 * gets its enable delay before the first check.
		 */
		ln8411_kick(ln, LN8411_ENABLE_DELAY_T);
		return;
	}

	if (ln->behaviour != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) {
		ln8411_stop(ln, LN8411_END_NONE, "inhibited");
		next = LN8411_IDLE_T;
	} else {
		next = ln8411_step(ln, &why);
		if (next <= 0) {
			ln8411_stop(ln, LN8411_END_FAIL, why ?: "error");
			next = LN8411_IDLE_T;
		} else if (why) {
			ln8411_stop(ln, LN8411_END_DONE, why);
			next = LN8411_IDLE_T;
		}
	}

	ln8411_queue(ln, next);
}

/* Power supply ------------------------------------------------------------- */

static int ln8411_get_property(struct power_supply *psy,
			       enum power_supply_property psp,
			       union power_supply_propval *val)
{
	struct ln8411 *ln = power_supply_get_drvdata(psy);
	bool active;

	guard(mutex)(&ln->lock);
	active = ln->state != LN8411_IDLE;

	switch (psp) {
	case POWER_SUPPLY_PROP_ONLINE:
		val->intval = active;
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		val->intval = active ? POWER_SUPPLY_STATUS_CHARGING :
				       POWER_SUPPLY_STATUS_NOT_CHARGING;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_TYPE:
		val->intval = active ? POWER_SUPPLY_CHARGE_TYPE_FAST :
				       POWER_SUPPLY_CHARGE_TYPE_NONE;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
		val->intval = ln->behaviour;
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX:
		val->intval = min(ln->cc_max_cfg, ln->cc_limit);
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT:
		val->intval = active ? ln->cc_max : 0;
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE:
		val->intval = ln->fv;
		return 0;
	case POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT:
		val->intval = active ? ln->iin_cc : 0;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		if (!active || !ln->hw_ready) {
			val->intval = 0;
			return 0;
		}
		return ln8411_read_adc(ln, LN8411_ADC_IBUS, &val->intval);
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		if (!ln->hw_ready)
			return -ENODATA;
		return ln8411_read_adc(ln, LN8411_ADC_VBUS, &val->intval);
	case POWER_SUPPLY_PROP_TEMP:
		if (!ln->hw_ready)
			return -ENODATA;
		return ln8411_read_adc(ln, LN8411_ADC_TDIE, &val->intval);
	default:
		return -EINVAL;
	}
}

static int ln8411_set_property(struct power_supply *psy,
			       enum power_supply_property psp,
			       const union power_supply_propval *val)
{
	struct ln8411 *ln = power_supply_get_drvdata(psy);

	switch (psp) {
	case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
		if (val->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO &&
		    val->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE)
			return -EINVAL;
		scoped_guard(mutex, &ln->lock) {
			ln->behaviour = val->intval;
			/* asked for again: past failures are forgiven */
			if (ln->end == LN8411_END_FAIL ||
			    ln->end == LN8411_END_GIVEN_UP) {
				ln->end = LN8411_END_NONE;
				ln->fails = 0;
			}
		}
		break;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX:
		if (val->intval < 0)
			return -EINVAL;
		scoped_guard(mutex, &ln->lock)
			ln->cc_limit = val->intval;
		break;
	default:
		return -EINVAL;
	}

	ln8411_kick(ln, 0);
	power_supply_changed(psy);
	return 0;
}

static int ln8411_property_is_writeable(struct power_supply *psy,
					enum power_supply_property psp)
{
	return psp == POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR ||
	       psp == POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX;
}

/* The adapter came or went, or its contract changed: look now. */
static void ln8411_external_power_changed(struct power_supply *psy)
{
	struct ln8411 *ln = power_supply_get_drvdata(psy);

	/* a running session checks the adapter at each step */
	if (READ_ONCE(ln->state) == LN8411_IDLE)
		ln8411_kick(ln, LN8411_PDMSG_WAIT_T);
}

static const enum power_supply_property ln8411_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE,
	POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_TEMP,
};

static const struct power_supply_desc ln8411_desc = {
	.name = "ln8411-charger",
	.type = POWER_SUPPLY_TYPE_USB,
	.properties = ln8411_props,
	.num_properties = ARRAY_SIZE(ln8411_props),
	.get_property = ln8411_get_property,
	.set_property = ln8411_set_property,
	.property_is_writeable = ln8411_property_is_writeable,
	.external_power_changed = ln8411_external_power_changed,
	.charge_behaviours = BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) |
			     BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE),
};

/* Cooling: each state takes an eighth of the charge current off. */
static int ln8411_get_max_state(struct thermal_cooling_device *cdev,
				unsigned long *state)
{
	*state = LN8411_COOLING_STATES;
	return 0;
}

static int ln8411_get_cur_state(struct thermal_cooling_device *cdev,
				unsigned long *state)
{
	struct ln8411 *ln = cdev->devdata;

	*state = READ_ONCE(ln->cool_state);
	return 0;
}

static int ln8411_set_cur_state(struct thermal_cooling_device *cdev,
				unsigned long state)
{
	struct ln8411 *ln = cdev->devdata;

	if (state > LN8411_COOLING_STATES)
		return -EINVAL;
	WRITE_ONCE(ln->cool_state, state);
	/* a running session takes it at its next step */
	return 0;
}

static const struct thermal_cooling_device_ops ln8411_cooling_ops = {
	.get_max_state = ln8411_get_max_state,
	.get_cur_state = ln8411_get_cur_state,
	.set_cur_state = ln8411_set_cur_state,
};

/* Probe ---------------------------------------------------------------------- */

/* Stop for good: no more work, everything handed back. */
static void ln8411_finish(struct ln8411 *ln, const char *why)
{
	WRITE_ONCE(ln->dead, true);
	cancel_delayed_work_sync(&ln->work);
	guard(mutex)(&ln->lock);
	ln->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;
	ln8411_stop(ln, LN8411_END_NONE, why);
}

static void ln8411_teardown(void *data)
{
	ln8411_finish(data, "removed");
}

static struct power_supply *ln8411_get_psy(struct device *dev,
					   const char *prop)
{
	struct power_supply *psy;

	psy = devm_power_supply_get_by_reference(dev, prop);
	if (IS_ERR(psy))
		return ERR_PTR(dev_err_probe(dev, PTR_ERR(psy),
					     "no %s\n", prop));
	if (!psy)
		return ERR_PTR(dev_err_probe(dev, -EPROBE_DEFER,
					     "%s is not there yet\n", prop));
	return psy;
}

static int ln8411_probe(struct i2c_client *client)
{
	struct power_supply_config cfg = {};
	struct thermal_cooling_device *cdev;
	struct device *dev = &client->dev;
	unsigned int id, rev;
	struct ln8411 *ln;
	int ret;

	ln = devm_kzalloc(dev, sizeof(*ln), GFP_KERNEL);
	if (!ln)
		return -ENOMEM;

	ln->dev = dev;
	i2c_set_clientdata(client, ln);
	INIT_DELAYED_WORK(&ln->work, ln8411_work);
	ret = devm_mutex_init(dev, &ln->lock);
	if (ret)
		return ret;

	ln->map = devm_regmap_init_i2c(client, &ln8411_regmap);
	if (IS_ERR(ln->map))
		return PTR_ERR(ln->map);

	ln->pd = ln8411_get_psy(dev, "power-supplies");
	if (IS_ERR(ln->pd))
		return PTR_ERR(ln->pd);
	ln->main_chg = ln8411_get_psy(dev, "cirrus,main-charger");
	if (IS_ERR(ln->main_chg))
		return PTR_ERR(ln->main_chg);
	ln->fg = ln8411_get_psy(dev, "cirrus,fuel-gauge");
	if (IS_ERR(ln->fg))
		return PTR_ERR(ln->fg);

	ln->si_fet_ovp_drive = device_property_read_bool(dev,
						"cirrus,si-fet-ovp-drive");
	ln->iin_cfg_max = 3000000;
	device_property_read_u32(dev, "cirrus,input-current-limit-microamp",
				 &ln->iin_cfg_max);
	ret = device_property_read_u32(dev, "cirrus,charge-current-max-microamp",
				       &ln->cc_max_cfg);
	if (!ret)
		ret = device_property_read_u32(dev,
					       "cirrus,charge-voltage-microvolt",
					       &ln->fv);
	if (!ret)
		ret = device_property_read_u32(dev,
					       "cirrus,handover-current-microamp",
					       &ln->handover_ua);
	if (ret)
		return dev_err_probe(dev, ret, "the charge limits are missing\n");

	ln->temp_min = 200;
	ln->temp_max = 420;
	{
		s32 range[2];

		if (!device_property_read_u32_array(dev,
				"cirrus,battery-temp-range-millicelsius",
				(u32 *)range, ARRAY_SIZE(range))) {
			ln->temp_min = range[0] / 100;
			ln->temp_max = range[1] / 100;
		}
	}

	/* The charge voltage must stay under the pump's VBAT OVP. */
	if (ln->fv < 3600000 || ln->fv > LN8411_VBAT_OVP_UV - 100000 ||
	    ln->cc_max_cfg < LN8411_CC_MIN || ln->handover_ua < 0 ||
	    ln->temp_min >= ln->temp_max)
		return dev_err_probe(dev, -EINVAL, "bad charge limits\n");

	ln->cc_limit = ln->cc_max_cfg;
	ln->behaviour = auto_start ? POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO :
				     POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;

	ret = regmap_read(ln->map, LN8411_DEVICE_ID, &id);
	if (!ret)
		ret = regmap_read(ln->map, LN8411_BC_STS_C, &rev);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read the chip ID\n");
	ln->chip_rev = FIELD_GET(LN8411_CHIP_REV, rev);
	dev_info(dev, "device ID %#04x, revision %u\n", id, ln->chip_rev);

	ret = ln8411_hw_init(ln);
	if (ret)
		return dev_err_probe(dev, ret, "failed to set up the chip\n");

	ret = devm_device_init_wakeup(dev);
	if (ret)
		return ret;

	cfg.drv_data = ln;
	cfg.fwnode = dev_fwnode(dev);
	ln->psy = devm_power_supply_register(dev, &ln8411_desc, &cfg);
	if (IS_ERR(ln->psy))
		return dev_err_probe(dev, PTR_ERR(ln->psy),
				     "failed to register the power supply\n");

	/* stopped while the power supplies are all still there */
	ret = devm_add_action_or_reset(dev, ln8411_teardown, ln);
	if (ret)
		return ret;

	cdev = devm_thermal_of_cooling_device_register(dev, 0, "ln8411", ln,
						       &ln8411_cooling_ops);
	if (IS_ERR(cdev))
		dev_warn(dev, "no cooling device: %pe\n", cdev);

	ln8411_queue(ln, LN8411_IDLE_T);
	return 0;
}

/* Back to the main charger before the system goes. */
static void ln8411_shutdown(struct i2c_client *client)
{
	ln8411_finish(i2c_get_clientdata(client), "shutdown");
}

static const struct of_device_id ln8411_of_match[] = {
	{ .compatible = "cirrus,ln8411" },
	{ }
};
MODULE_DEVICE_TABLE(of, ln8411_of_match);

static const struct i2c_device_id ln8411_id[] = {
	{ "ln8411" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, ln8411_id);

static struct i2c_driver ln8411_driver = {
	.driver = {
		.name = "ln8411",
		.of_match_table = ln8411_of_match,
	},
	.probe = ln8411_probe,
	.shutdown = ln8411_shutdown,
	.id_table = ln8411_id,
};
module_i2c_driver(ln8411_driver);

MODULE_DESCRIPTION("LN8411 direct charger with USB PD PPS");
MODULE_LICENSE("GPL");
