// SPDX-License-Identifier: GPL-2.0-only
/*
 * Maxim MAX77779 battery charger: status, charge inhibit and charge voltage.
 *
 * The charger runs under its own (OTP) and the bootloader's settings. This
 * driver reports what it is doing and can stop charging: inhibit-charge puts
 * it in buck-only mode, so the battery is no longer charged and USB powers
 * the system, though with the battery near full the battery still supplies
 * part of the load.
 *
 * With a monitored-battery that gives constant-charge-voltage-max-microvolt,
 * it also sets the charge (CV) voltage from the battery's temperature, read
 * from the supply this charger feeds (the fuel gauge): the full voltage
 * inside alert-celsius, a reduced one between alert-celsius and
 * operating-range-celsius, and no charging outside it. Without a battery
 * temperature the voltage the bootloader set is left alone. Before it raises
 * the voltage, the charge current is capped at 0.5C. The charger's
 * own JEITA protection stays as configured.
 *
 * The input current limit follows the supply this charger is fed by (the
 * USB-C port's TCPM: its current_max, i.e. the PD contract or the Type-C
 * Rp level), up to 3 A, and userspace can set it (0.1-3 A). The chip goes
 * back to its 500 mA reset value after an input re-detection, so the poll
 * puts the limit back. The interrupt registers (clear
 * on read) are never read, and the state is polled.
 *
 * Register fields from Google's driver (google-modules/bms at 183509aff980:
 * max77779_charger.c, GPL, and max77779_v20240115_regs.h).
 */

#include <linux/bitfield.h>
#include <linux/bits.h>
#include <linux/i2c.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/workqueue.h>

#define MAX77779_CHG_INT_OK		0xb6
#define  MAX77779_CHGIN_OK		BIT(6)
#define  MAX77779_WCIN_OK		BIT(5)
#define  MAX77779_INPUT_OK		(MAX77779_CHGIN_OK | MAX77779_WCIN_OK)
#define MAX77779_CHG_DETAILS_01		0xb8
#define  MAX77779_CHG_DTLS		GENMASK(3, 0)
#define MAX77779_CHG_CNFG_00		0xbc
#define  MAX77779_MODE			GENMASK(3, 0)
#define  MAX77779_MODE_BUCK		0x4
#define  MAX77779_MODE_CHG_BUCK		0x5
#define MAX77779_CHG_CNFG_02		0xbe
#define  MAX77779_CHGCC			GENMASK(5, 0)
#define MAX77779_CHG_CNFG_04		0xc0
#define  MAX77779_CHG_CV_PRM		GENMASK(5, 0)
#define MAX77779_CHG_CNFG_08		0xc4
#define  MAX77779_THM1_JEITA_EN		BIT(2)
#define MAX77779_CHG_CNFG_09		0xc5
#define  MAX77779_CHGIN_ILIM		GENMASK(6, 0)

#define MAX77779_POLL_MS		10000
#define MAX77779_ILIM_MIN_UA		100000
#define MAX77779_ILIM_MAX_UA		3000000

/*
 * The charge voltage outside alert-celsius: the lowest step of the stock
 * Pixel 9 Pro XL step-charging table (google,chg-cv-limits 4.2-4.48 V), the
 * only one stock allows at every temperature at which it charges.
 */
#define MAX77779_CV_ALERT_UV		4200000

/*
 * The charge current at most, in tenths of C: 0.5C. Stock's
 * google,chg-cc-limits allow 0.5C or more wherever this driver lets the
 * battery charge (above 4.35 V and from 42 to 46 C up to 4.48 V, from 0 to
 * 10 and 46 to 48 C up to 4.2 V); this charger has a single current, so it
 * is capped for the highest step.
 */
#define MAX77779_CC_MAX_TENTHS_C	5

/*
 * Stock step charging (Pixel 9 Pro XL, DTBO 34 google,battery):
 * chg-temp-limits 0, 10, 20, 42, 46, 48, 55 C; chg-cv-limits 4.20, 4.25,
 * 4.30, 4.35, 4.48 V; chg-cc-limits in tenths of C, one row per band, one
 * column per voltage step (the battery below that step's voltage). Stock
 * shares these currents with its direct charger; this switching charger
 * stops at 4 A (CHGCC 0x3c) and its input limit bounds it further.
 */
static bool step_cc = true;
module_param(step_cc, bool, 0644);
MODULE_PARM_DESC(step_cc, "Charge current from the stock step-charging table (default on); off: at most 0.5C");

static const int max77779_step_temp[] = { 0, 100, 200, 420, 460, 480, 550 };
static const int max77779_step_uv[] = { 4200000, 4250000, 4300000, 4350000, 4480000 };
static const u8 max77779_step_cc[6][5] = {
	{  5,  3,  3,  0,  0 },
	{ 10, 10, 10,  5,  5 },
	{ 15, 15, 15, 15,  5 },
	{ 15, 15,  5,  5,  5 },
	{  5,  5,  5,  0,  0 },
	{  3,  0,  0,  0,  0 },
};
#define MAX77779_STEP_HYST_UV		50000
#define MAX77779_STEP_FLOOR_TENTHS_C	3
#define MAX77779_CC_HW_MAX_UA		4000000

/* CHG_DETAILS_01.CHG_DTLS */
enum {
	MAX77779_DTLS_DEAD_BATTERY = 0x0,
	MAX77779_DTLS_FAST_CC = 0x1,
	MAX77779_DTLS_FAST_CV = 0x2,
	MAX77779_DTLS_TOP_OFF = 0x3,
	MAX77779_DTLS_DONE = 0x4,
};

struct max77779_charger {
	struct device *dev;
	struct regmap *map;
	struct power_supply *psy;
	struct delayed_work poll;
	/* serialises the mode changes */
	struct mutex lock;
	unsigned int last;
	int behaviour;
	bool held;
	/* charge voltage control, only with a monitored battery */
	struct power_supply_battery_info *info;
	int cv_found_uv;
	int cv_uv;
	bool too_hot_or_cold;
	/* the input limit asked for, in uA; 0: leave the chip's own */
	int ilim_ua;
	/* the step-charging column in use (index into the voltage steps) */
	int cc_col;
};

static bool max77779_charger_readable(struct device *dev, unsigned int reg)
{
	return reg >= MAX77779_CHG_INT_OK && reg <= MAX77779_CHG_CNFG_09;
}

static bool max77779_charger_writeable(struct device *dev, unsigned int reg)
{
	return reg == MAX77779_CHG_CNFG_00 || reg == MAX77779_CHG_CNFG_02 ||
	       reg == MAX77779_CHG_CNFG_04 || reg == MAX77779_CHG_CNFG_09;
}

/* CHGIN_ILIM: 0 off, 1-3 100 mA, then 125 mA in 25 mA steps */
static int max77779_ilim_to_ua(unsigned int v)
{
	return !v ? 0 : v < 4 ? 100000 : 125000 + (v - 4) * 25000;
}

static unsigned int max77779_ua_to_ilim(int ua)
{
	ua = clamp(ua, MAX77779_ILIM_MIN_UA, MAX77779_ILIM_MAX_UA);
	return ua < 125000 ? 1 : 4 + (ua - 125000) / 25000;
}

/* Put the asked-for input limit back if the chip has another; under lock. */
static int max77779_charger_apply_ilim(struct max77779_charger *chg)
{
	unsigned int v, want;
	int ret;

	if (!chg->ilim_ua)
		return 0;
	want = max77779_ua_to_ilim(chg->ilim_ua);
	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_09, &v);
	if (ret)
		return ret;
	if (FIELD_GET(MAX77779_CHGIN_ILIM, v) == want)
		return 0;
	return regmap_update_bits(chg->map, MAX77779_CHG_CNFG_09,
				  MAX77779_CHGIN_ILIM,
				  FIELD_PREP(MAX77779_CHGIN_ILIM, want));
}

static const struct regmap_config max77779_charger_regmap = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = MAX77779_CHG_CNFG_09,
	.readable_reg = max77779_charger_readable,
	.writeable_reg = max77779_charger_writeable,
	.cache_type = REGCACHE_NONE,
};

/* CHG_CNFG_00 is not behind CHGPROT (unlike CNFG_01, 03, 07-08 and 13 on). */
static int max77779_charger_set_mode(struct max77779_charger *chg,
				     unsigned int mode)
{
	return regmap_update_bits(chg->map, MAX77779_CHG_CNFG_00,
				  MAX77779_MODE, mode);
}

/* CHG_CV_PRM: 4.0 V + 10 mV steps to 0x37 (4.55 V), then 3.8 and 3.9 V */
static int max77779_cv_to_uv(unsigned int v)
{
	if (v < 0x38)
		return 4000000 + v * 10000;
	if (v == 0x38)
		return 3800000;
	if (v == 0x39)
		return 3900000;
	return -EINVAL;
}

static unsigned int max77779_uv_to_cv(int uv)
{
	if (uv >= 4550000)
		return 0x37;
	if (uv < 4000000)
		return uv < 3900000 ? 0x38 : 0x39;
	return (uv - 4000000) / 10000;
}

static int max77779_charger_read_cv(struct max77779_charger *chg, int *uv)
{
	unsigned int v;
	int ret;

	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_04, &v);
	if (ret)
		return ret;
	ret = max77779_cv_to_uv(FIELD_GET(MAX77779_CHG_CV_PRM, v));
	if (ret < 0)
		return ret;
	*uv = ret;
	return 0;
}

/* CHGCC as Google's driver reads and writes it */
static int max77779_cc_to_ua(unsigned int v)
{
	if (!v)
		return 0;
	if (v < 3)
		return 133000;
	if (v >= 0x3c)
		return 4000000;
	return 133000 + (v - 2) * 66670;
}

static unsigned int max77779_ua_to_cc(int ua)
{
	if (ua <= 200000)
		return 0x03;
	if (ua >= 4000000)
		return 0x3c;
	return 0x3 + (ua - 200000) / 66670;
}

/* Never charge faster than MAX77779_CC_MAX_TENTHS_C of the design capacity. */
static int max77779_charger_cap_cc(struct max77779_charger *chg)
{
	int cap = chg->info->charge_full_design_uah / 10 * MAX77779_CC_MAX_TENTHS_C;
	unsigned int v, want;
	int ret;

	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_02, &v);
	if (ret)
		return ret;
	if (max77779_cc_to_ua(FIELD_GET(MAX77779_CHGCC, v)) <= cap)
		return 0;
	want = max77779_ua_to_cc(cap);
	ret = regmap_update_bits(chg->map, MAX77779_CHG_CNFG_02, MAX77779_CHGCC, want);
	if (!ret)
		dev_info(chg->dev, "charge current capped at %d uA\n",
			 max77779_cc_to_ua(want));
	return ret;
}

static int max77779_charger_write_cv(struct max77779_charger *chg, int uv)
{
	return regmap_update_bits(chg->map, MAX77779_CHG_CNFG_04,
				  MAX77779_CHG_CV_PRM, max77779_uv_to_cv(uv));
}

static int max77779_charger_status(struct max77779_charger *chg, int *status)
{
	unsigned int ok, dtls;
	int ret;

	ret = regmap_read(chg->map, MAX77779_CHG_INT_OK, &ok);
	if (ret)
		return ret;
	ret = regmap_read(chg->map, MAX77779_CHG_DETAILS_01, &dtls);
	if (ret)
		return ret;

	if (!(ok & MAX77779_INPUT_OK))
		*status = POWER_SUPPLY_STATUS_DISCHARGING;
	else if (chg->held || chg->too_hot_or_cold)
		*status = POWER_SUPPLY_STATUS_NOT_CHARGING;
	else
		switch (FIELD_GET(MAX77779_CHG_DTLS, dtls)) {
		case MAX77779_DTLS_DEAD_BATTERY:
		case MAX77779_DTLS_FAST_CC:
		case MAX77779_DTLS_FAST_CV:
		case MAX77779_DTLS_TOP_OFF:
			*status = POWER_SUPPLY_STATUS_CHARGING;
			break;
		case MAX77779_DTLS_DONE:
			*status = POWER_SUPPLY_STATUS_FULL;
			break;
		default:
			*status = POWER_SUPPLY_STATUS_NOT_CHARGING;
		}

	return 0;
}

static int max77779_charger_charge_type(struct max77779_charger *chg, int *type)
{
	unsigned int ok, dtls;
	int ret;

	ret = regmap_read(chg->map, MAX77779_CHG_INT_OK, &ok);
	if (ret)
		return ret;
	ret = regmap_read(chg->map, MAX77779_CHG_DETAILS_01, &dtls);
	if (ret)
		return ret;

	if (!(ok & MAX77779_INPUT_OK) || chg->held || chg->too_hot_or_cold) {
		*type = POWER_SUPPLY_CHARGE_TYPE_NONE;
		return 0;
	}

	switch (FIELD_GET(MAX77779_CHG_DTLS, dtls)) {
	case MAX77779_DTLS_DEAD_BATTERY:
		*type = POWER_SUPPLY_CHARGE_TYPE_TRICKLE;
		break;
	case MAX77779_DTLS_FAST_CC:
		*type = POWER_SUPPLY_CHARGE_TYPE_FAST;
		break;
	case MAX77779_DTLS_FAST_CV:
	case MAX77779_DTLS_TOP_OFF:
		*type = POWER_SUPPLY_CHARGE_TYPE_STANDARD;
		break;
	default:
		*type = POWER_SUPPLY_CHARGE_TYPE_NONE;
	}

	return 0;
}

static int max77779_charger_get_property(struct power_supply *psy,
					 enum power_supply_property psp,
					 union power_supply_propval *val)
{
	struct max77779_charger *chg = power_supply_get_drvdata(psy);
	unsigned int v;
	int ret;

	switch (psp) {
	case POWER_SUPPLY_PROP_ONLINE:
		ret = regmap_read(chg->map, MAX77779_CHG_INT_OK, &v);
		if (ret)
			return ret;
		val->intval = !!(v & MAX77779_INPUT_OK);
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		return max77779_charger_status(chg, &val->intval);
	case POWER_SUPPLY_PROP_CHARGE_TYPE:
		return max77779_charger_charge_type(chg, &val->intval);
	case POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT:
		/* CHGIN_ILIM: 0 off, 1-3 100 mA, then 125 mA in 25 mA steps */
		ret = regmap_read(chg->map, MAX77779_CHG_CNFG_09, &v);
		if (ret)
			return ret;
		val->intval = max77779_ilim_to_ua(FIELD_GET(MAX77779_CHGIN_ILIM, v));
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT:
		/* CHGCC as Google's driver reads it: 0 off, 1-2 133 mA, 4 A max */
		ret = regmap_read(chg->map, MAX77779_CHG_CNFG_02, &v);
		if (ret)
			return ret;
		v = FIELD_GET(MAX77779_CHGCC, v);
		if (!v)
			val->intval = 0;
		else if (v < 3)
			val->intval = 133000;
		else if (v >= 0x3c)
			val->intval = 4000000;
		else
			val->intval = 133000 + (v - 2) * 66670;
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE:
		return max77779_charger_read_cv(chg, &val->intval);
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE_MAX:
		if (!chg->info)
			return -ENODATA;
		val->intval = chg->info->constant_charge_voltage_max_uv;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
		val->intval = chg->behaviour;
		return 0;
	default:
		return -EINVAL;
	}
}

static int max77779_charger_set_property(struct power_supply *psy,
					 enum power_supply_property psp,
					 const union power_supply_propval *val)
{
	struct max77779_charger *chg = power_supply_get_drvdata(psy);
	bool hold;
	int ret;

	if (psp == POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT) {
		if (val->intval < MAX77779_ILIM_MIN_UA ||
		    val->intval > MAX77779_ILIM_MAX_UA)
			return -EINVAL;
		scoped_guard(mutex, &chg->lock) {
			chg->ilim_ua = val->intval;
			ret = max77779_charger_apply_ilim(chg);
		}
		if (ret)
			return ret;
		power_supply_changed(chg->psy);
		return 0;
	}

	if (psp != POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR)
		return -EINVAL;
	if (val->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO &&
	    val->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE)
		return -EINVAL;

	hold = val->intval == POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;

	scoped_guard(mutex, &chg->lock) {
		if (hold != chg->held && !chg->too_hot_or_cold) {
			ret = max77779_charger_set_mode(chg, hold ?
							MAX77779_MODE_BUCK :
							MAX77779_MODE_CHG_BUCK);
			if (ret)
				return ret;
		}
		chg->held = hold;
		chg->behaviour = val->intval;
	}

	power_supply_changed(chg->psy);
	return 0;
}

static int max77779_charger_property_is_writeable(struct power_supply *psy,
						  enum power_supply_property psp)
{
	return psp == POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR ||
	       psp == POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT;
}

/* The USB-C port's supply (TCPM) changed: follow its current_max. */
static void max77779_charger_external_power_changed(struct power_supply *psy)
{
	struct max77779_charger *chg = power_supply_get_drvdata(psy);
	union power_supply_propval val;

	if (power_supply_get_property_from_supplier(psy,
			POWER_SUPPLY_PROP_CURRENT_MAX, &val) || val.intval <= 0)
		return;

	scoped_guard(mutex, &chg->lock) {
		chg->ilim_ua = clamp(val.intval, MAX77779_ILIM_MIN_UA,
				     MAX77779_ILIM_MAX_UA);
		if (max77779_charger_apply_ilim(chg))
			dev_warn(chg->dev, "cannot set the input limit\n");
	}
}

static const enum power_supply_property max77779_charger_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE_MAX,
	POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR,
};

static const struct power_supply_desc max77779_charger_desc = {
	.name = "max77779-charger",
	.type = POWER_SUPPLY_TYPE_USB,
	.properties = max77779_charger_props,
	.num_properties = ARRAY_SIZE(max77779_charger_props),
	.get_property = max77779_charger_get_property,
	.set_property = max77779_charger_set_property,
	.property_is_writeable = max77779_charger_property_is_writeable,
	.external_power_changed = max77779_charger_external_power_changed,
	.charge_behaviours = BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) |
			     BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE),
};

struct max77779_battery_temp {
	const char *charger;
	int temp;
	int uv;
	bool found;
};

/* The temperature of a supply this charger feeds (the fuel gauge). */
static int max77779_charger_fed_temp(struct power_supply *psy, void *data)
{
	struct max77779_battery_temp *bt = data;
	union power_supply_propval val;
	size_t i;

	if (psy->desc->type != POWER_SUPPLY_TYPE_BATTERY)
		return 0;
	for (i = 0; i < psy->num_supplies; i++) {
		if (strcmp(psy->supplied_from[i], bt->charger))
			continue;
		if (power_supply_get_property(psy, POWER_SUPPLY_PROP_TEMP, &val))
			return 0;
		bt->temp = val.intval;
		bt->found = true;
		if (!power_supply_get_property(psy, POWER_SUPPLY_PROP_VOLTAGE_NOW, &val))
			bt->uv = val.intval;
		return 1;
	}
	return 0;
}

/*
 * The charge voltage for the battery's temperature, in tenths of a degree,
 * or 0 when it must not charge at all.
 */
static int max77779_charger_cv_for(struct max77779_charger *chg, int temp)
{
	const struct power_supply_battery_info *info = chg->info;

	if (temp < info->temp_min * 10 || temp >= info->temp_max * 10)
		return 0;
	if (temp < info->temp_alert_min * 10 || temp >= info->temp_alert_max * 10)
		return min(MAX77779_CV_ALERT_UV, info->constant_charge_voltage_max_uv);
	return info->constant_charge_voltage_max_uv;
}

/*
 * Set the charge current from the stock step table for the battery's
 * temperature (tenths of a degree) and voltage; under chg->lock.
 */
static int max77779_charger_step_cc(struct max77779_charger *chg,
				    const struct max77779_battery_temp *bt)
{
	int band, col, tenths, ua, ret;
	unsigned int v, want;

	if (bt->uv <= 0)
		return 0;
	for (band = 0; band < ARRAY_SIZE(max77779_step_cc); band++)
		if (bt->temp >= max77779_step_temp[band] &&
		    bt->temp < max77779_step_temp[band + 1])
			break;
	if (band == ARRAY_SIZE(max77779_step_cc))
		return 0;	/* outside the table: the voltage policy stops */
	for (col = 0; col < ARRAY_SIZE(max77779_step_uv) - 1; col++)
		if (bt->uv < max77779_step_uv[col])
			break;
	/* step down only once well below the step reached */
	if (col < chg->cc_col &&
	    bt->uv > max77779_step_uv[chg->cc_col - 1] - MAX77779_STEP_HYST_UV)
		col = chg->cc_col;
	chg->cc_col = col;

	tenths = max77779_step_cc[band][col] ?: MAX77779_STEP_FLOOR_TENTHS_C;
	ua = min(chg->info->charge_full_design_uah / 10 * tenths,
		 MAX77779_CC_HW_MAX_UA);
	want = max77779_ua_to_cc(ua);
	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_02, &v);
	if (ret)
		return ret;
	if (FIELD_GET(MAX77779_CHGCC, v) == want)
		return 0;
	ret = regmap_update_bits(chg->map, MAX77779_CHG_CNFG_02,
				 MAX77779_CHGCC, want);
	if (!ret)
		dev_info(chg->dev, "battery at %d.%d C, %d mV: charge current %d uA\n",
			 bt->temp / 10, abs(bt->temp % 10), bt->uv / 1000,
			 max77779_cc_to_ua(want));
	return ret;
}

static void max77779_charger_update_cv(struct max77779_charger *chg)
{
	struct max77779_battery_temp bt = { .charger = chg->psy->desc->name };
	bool stop;
	int uv;

	if (!chg->info)
		return;
	power_supply_for_each_psy(&bt, max77779_charger_fed_temp);
	if (!bt.found)
		return;

	uv = max77779_charger_cv_for(chg, bt.temp);
	stop = !uv;

	guard(mutex)(&chg->lock);
	if (stop != chg->too_hot_or_cold) {
		/* Leaving the hold goes back to what userspace asked for. */
		if (max77779_charger_set_mode(chg, stop || chg->held ?
					      MAX77779_MODE_BUCK :
					      MAX77779_MODE_CHG_BUCK))
			return;
		chg->too_hot_or_cold = stop;
		dev_info(chg->dev, "battery at %d.%d C: charging %s\n",
			 bt.temp / 10, abs(bt.temp % 10),
			 stop ? "stopped" : "allowed");
	}
	if (stop)
		return;
	/* the current first: only then a higher voltage */
	if (step_cc ? max77779_charger_step_cc(chg, &bt) :
	    uv > chg->cv_uv && max77779_charger_cap_cc(chg))
		return;
	if (uv == chg->cv_uv)
		return;
	if (max77779_charger_write_cv(chg, uv))
		return;
	chg->cv_uv = uv;
	dev_info(chg->dev, "battery at %d.%d C: charge voltage %d uV\n",
		 bt.temp / 10, abs(bt.temp % 10), uv);
}

/* Tell the gauge and userspace when the input or the charge state changes. */
static void max77779_charger_poll(struct work_struct *work)
{
	struct max77779_charger *chg =
		container_of(to_delayed_work(work), struct max77779_charger, poll);
	unsigned int ok = 0, dtls = 0, now;

	max77779_charger_update_cv(chg);

	if (!regmap_read(chg->map, MAX77779_CHG_INT_OK, &ok) &&
	    !regmap_read(chg->map, MAX77779_CHG_DETAILS_01, &dtls)) {
		now = (ok & MAX77779_INPUT_OK) << 8 |
		      FIELD_GET(MAX77779_CHG_DTLS, dtls);
		if (now != chg->last) {
			chg->last = now;
			power_supply_changed(chg->psy);
		}
		/* An input re-detection resets CHGIN_ILIM to 500 mA. */
		if (ok & MAX77779_CHGIN_OK) {
			scoped_guard(mutex, &chg->lock)
				max77779_charger_apply_ilim(chg);
		}
	}

	queue_delayed_work(system_freezable_wq, &chg->poll,
			   msecs_to_jiffies(MAX77779_POLL_MS));
}

/*
 * Leave the charger charging, as it is normally found, at the voltage the
 * bootloader set.
 */
static void max77779_charger_restore(void *data)
{
	struct max77779_charger *chg = data;

	if (chg->info && chg->cv_uv && chg->cv_uv != chg->cv_found_uv)
		max77779_charger_write_cv(chg, chg->cv_found_uv);
	if (chg->held || chg->too_hot_or_cold)
		max77779_charger_set_mode(chg, MAX77779_MODE_CHG_BUCK);
}

static void max77779_charger_cancel_poll(void *data)
{
	struct max77779_charger *chg = data;

	cancel_delayed_work_sync(&chg->poll);
}

static int max77779_charger_probe(struct i2c_client *client)
{
	struct power_supply_config cfg = {};
	struct device *dev = &client->dev;
	struct max77779_charger *chg;
	unsigned int mode;
	int ret;

	chg = devm_kzalloc(dev, sizeof(*chg), GFP_KERNEL);
	if (!chg)
		return -ENOMEM;

	chg->dev = dev;
	i2c_set_clientdata(client, chg);
	chg->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO;
	chg->last = ~0U;
	INIT_DELAYED_WORK(&chg->poll, max77779_charger_poll);

	ret = devm_mutex_init(dev, &chg->lock);
	if (ret)
		return ret;

	chg->map = devm_regmap_init_i2c(client, &max77779_charger_regmap);
	if (IS_ERR(chg->map))
		return PTR_ERR(chg->map);

	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_00, &mode);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read the mode\n");
	/*
	 * An inhibit survives a warm reboot (the PMIC stays powered): start
	 * from the mode found, so auto restores charging. Leaving inhibit
	 * always goes back to charging and buck.
	 */
	mode = FIELD_GET(MAX77779_MODE, mode);
	if (mode == MAX77779_MODE_BUCK) {
		chg->held = true;
		chg->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;
	} else if (mode != MAX77779_MODE_CHG_BUCK) {
		dev_warn(dev, "found in mode %#x, not charging and buck\n", mode);
	}

	/* Unwound in reverse: poll stopped, supply gone, then charging back. */
	ret = devm_add_action_or_reset(dev, max77779_charger_restore, chg);
	if (ret)
		return ret;

	ret = max77779_charger_read_cv(chg, &chg->cv_found_uv);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read the charge voltage\n");
	chg->cv_uv = chg->cv_found_uv;
	ret = regmap_read(chg->map, MAX77779_CHG_CNFG_08, &mode);
	if (ret)
		return ret;
	dev_info(dev, "charge voltage %d uV as found, JEITA %s\n",
		 chg->cv_found_uv, mode & MAX77779_THM1_JEITA_EN ? "on" : "off");

	cfg.drv_data = chg;
	cfg.fwnode = dev_fwnode(dev);
	chg->psy = devm_power_supply_register(dev, &max77779_charger_desc, &cfg);
	if (IS_ERR(chg->psy))
		return dev_err_probe(dev, PTR_ERR(chg->psy),
				     "failed to register the power supply\n");

	/*
	 * Only a battery that gives its full charge voltage and both
	 * temperature ranges, the alert range inside the operating one.
	 */
	if (!power_supply_get_battery_info(chg->psy, &chg->info)) {
		const struct power_supply_battery_info *info = chg->info;

		if (info->constant_charge_voltage_max_uv < 4000000 ||
		    info->constant_charge_voltage_max_uv > 4550000 ||
		    info->temp_min == INT_MIN || info->temp_max == INT_MAX ||
		    info->temp_alert_min == INT_MIN || info->temp_alert_max == INT_MAX ||
		    info->temp_min > info->temp_alert_min ||
		    info->temp_alert_min >= info->temp_alert_max ||
		    info->temp_alert_max > info->temp_max ||
		    info->charge_full_design_uah <= 0) {
			dev_warn(dev, "monitored battery incomplete: charge voltage left as found\n");
			chg->info = NULL;
		}
	}

	ret = devm_add_action_or_reset(dev, max77779_charger_cancel_poll, chg);
	if (ret)
		return ret;

	/* The port's supply may have registered first: take its limit now. */
	max77779_charger_external_power_changed(chg->psy);

	queue_delayed_work(system_freezable_wq, &chg->poll, 0);
	return 0;
}

/* Don't let an inhibit outlive the system: reboot with charging on. */
static void max77779_charger_shutdown(struct i2c_client *client)
{
	struct max77779_charger *chg = i2c_get_clientdata(client);

	cancel_delayed_work_sync(&chg->poll);
	max77779_charger_restore(chg);
}

static const struct of_device_id max77779_charger_of_match[] = {
	{ .compatible = "maxim,max77779-charger" },
	{ }
};
MODULE_DEVICE_TABLE(of, max77779_charger_of_match);

static const struct i2c_device_id max77779_charger_id[] = {
	{ "max77779-charger" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, max77779_charger_id);

static struct i2c_driver max77779_charger_driver = {
	.driver = {
		.name = "max77779-charger",
		.of_match_table = max77779_charger_of_match,
	},
	.probe = max77779_charger_probe,
	.shutdown = max77779_charger_shutdown,
	.id_table = max77779_charger_id,
};
module_i2c_driver(max77779_charger_driver);

MODULE_DESCRIPTION("Maxim MAX77779 battery charger status and charge inhibit");
MODULE_LICENSE("GPL");
