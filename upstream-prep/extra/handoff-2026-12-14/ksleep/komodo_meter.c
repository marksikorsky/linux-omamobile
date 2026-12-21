// SPDX-License-Identifier: GPL-2.0-only
/*
 * Temporary S2MPG14/15 power meter for Komodo #8 (no native ODPM driver).
 * Only the meter address space (0x0a) is written. Leave PMIC power, IRQs,
 * trims, thermal sensors and voltage controls alone. See Google's odpm.c
 * and Samsung's s2mpg1415-meter.h for the latch and accumulator format.
 */
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/firmware/samsung/exynos-acpm-protocol.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/suspend.h>
#include <linux/unaligned.h>

#define IPC_CH          2
#define METER_ADDR      0x0a
#define CTRL1           0x08
#define CTRL2           0x09
#define ASYNC_RD        BIT(7)
#define METER_ACC_MODE  0x0b
#define BUCKEN          0x0f
#define MUX             0x11
#define ACC_BASE        0x63
#define ACC_COUNT       0xab
#define NCH             12

static bool awake;
module_param(awake, bool, 0444);
MODULE_PARM_DESC(awake, "Include CPU and GPU converters (blocks suspend)");
static bool external;
module_param(external, bool, 0444);
MODULE_PARM_DESC(external, "Include the six board shunts and display supplies");

/*
 * Two enable bytes then twelve mux codes. In the suspend set, skip every
 * converter with odpm_disable_in_sleep in Komodo overlay 34.
 */
struct meter_set {
	u8 en[2];
	u8 mux[NCH];
};

static const struct meter_set idle_set[] = {
	{ { 0x91, 0 }, { 1, 5, 8, 0x28, 0x29, 0x2b, 0x2c, 0x31, 0x24, 0x39, 0x21, 0x22 } },
	{ { 0x7c, 0x0b }, { 3, 4, 5, 6, 7, 9, 10, 12, 0x21, 0x25, 0x27, 0x36 } },
};

static const struct meter_set awake_set[] = {
	{ { 0xff, 1 }, { 1, 2, 3, 4, 5, 6, 7, 8, 9, 0x2b, 0x2c, 0x31 } },
	{ { 0xff, 0x0f }, { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12 } },
};

static const struct meter_set external_set[] = {
	{ { 0, 0 }, { 0x5c, 0x5d, 0x5e, 0x2e, 0x23, 0x25, 0x26, 0x2a, 0x30, 0x32, 0x33, 0x35 } },
	{ { 0, 0xf0 }, { 0x5c, 0x5d, 0x5e, 14, 13, 15, 16, 0x22, 0x23, 0x35, 0x38, 0x36 } },
};

static const struct meter_set *layout;
static struct device *dev;
static struct acpm_handle *acpm;
static DEFINE_MUTEX(meter_lock);
static bool ready;
static int changed;

static int meter_read(u8 chip, u8 reg, u8 len, u8 *buf)
{
	return acpm->ops->pmic.bulk_read(acpm, IPC_CH, METER_ADDR, reg, chip, len, buf);
}

static int meter_write(u8 chip, u8 reg, u8 len, const u8 *buf)
{
	u8 verify[8];
	int ret;

	if (!len || len > sizeof(verify))
		return -EINVAL;
	ret = acpm->ops->pmic.bulk_write(acpm, IPC_CH, METER_ADDR, reg, chip, len, buf);
	ret = ret ?: meter_read(chip, reg, len, verify);
	if (ret)
		return ret;
	return memcmp(verify, buf, len) ? -EIO : 0;
}

/* Only claim the exact inactive configuration observed on this board. */
static int check_idle(u8 chip)
{
	u8 buf[8];
	int ret, i;

	ret = meter_read(chip, CTRL1, 2, buf);
	if (ret)
		return ret;
	if (buf[0] != 0x0c || buf[1] != 0x3b)
		return -EBUSY;
	ret = meter_read(chip, METER_ACC_MODE, 2, buf);
	if (ret)
		return ret;
	if (buf[0] != 0xff || buf[1] != 0x0f)
		return -EBUSY;
	for (i = 0; i < 2; i++) {
		ret = meter_read(chip, BUCKEN + 7 * i, 7, buf);
		if (ret)
			return ret;
		if (memchr_inv(buf, 0, 7))
			return -EBUSY;
	}
	return 0;
}

static int set_meter(u8 chip, bool on)
{
	static const struct meter_set off;
	const struct meter_set *set = on ? &layout[chip] : &off;
	u8 mode[2] = { on ? 0 : 0xff, on ? 0 : 0x0f };
	u8 enable = 0x0c | on;
	int ret;

	if (!on) {
		ret = meter_write(chip, CTRL1, 1, &enable);
		if (ret)
			return ret;
	}
	ret = meter_write(chip, MUX, 6, set->mux);
	ret = ret ?: meter_write(chip, MUX + 6, 6, set->mux + 6);
	ret = ret ?: meter_write(chip, BUCKEN, 2, set->en);
	ret = ret ?: meter_write(chip, METER_ACC_MODE, 2, mode);
	if (!ret && on)
		ret = meter_write(chip, CTRL1, 1, &enable);
	if (!ret && on && external) {
		enable |= BIT(1);
		ret = meter_write(chip, CTRL1, 1, &enable);
	}
	return ret;
}

static int capture(u8 chip, char *result)
{
	u8 buf[8] = {};
	unsigned int i, count;
	int len = 0, ret;

	ret = acpm->ops->pmic.update_reg(acpm, IPC_CH, METER_ADDR, CTRL2,
					  chip, ASYNC_RD, ASYNC_RD);
	if (ret)
		return ret;
	for (i = 0; i < 40; i++) {
		ret = meter_read(chip, CTRL2, 1, buf);
		if (ret)
			return ret;
		if (!(buf[0] & ASYNC_RD))
			break;
		usleep_range(1000, 1500);
	}
	if (buf[0] & ASYNC_RD)
		return -ETIMEDOUT;
	if (!result)
		return 0;

	ret = meter_read(chip, ACC_COUNT, 3, buf);
	if (ret)
		return ret;
	count = get_unaligned_le24(buf) & GENMASK(19, 0);
	len = sprintf(result, "%u %u", 14 + chip, count);
	for (i = 0; i < NCH; i++) {
		ret = meter_read(chip, ACC_BASE + 6 * i, 6, buf);
		if (ret)
			return ret;
		len += sprintf(result + len, " %02x=%llu", layout[chip].mux[i],
			       get_unaligned_le64(buf) & GENMASK_ULL(40, 0));
	}
	return len + sprintf(result + len, "\n");
}

/* Reading takes one sample and resets both accumulation intervals. */
static int get_sample(char *buf, const struct kernel_param *kp)
{
	int first, second;

	guard(mutex)(&meter_lock);
	if (!ready)
		return -EAGAIN;
	first = capture(0, buf);
	if (first < 0)
		return first;
	second = capture(1, buf + first);
	return second < 0 ? second : first + second;
}

static const struct kernel_param_ops read_ops = {
	.get = get_sample,
};
module_param_cb(sample, &read_ops, NULL, 0400);

static int block_sleep(struct notifier_block *nb, unsigned long action, void *arg)
{
	return action == PM_SUSPEND_PREPARE ? NOTIFY_BAD : NOTIFY_DONE;
}

static struct notifier_block prevent = { .notifier_call = block_sleep };

static void meter_release(void)
{
	mutex_lock(&meter_lock);
	ready = false;
	while (changed) {
		int chip = --changed;
		int ret = set_meter(chip, false);

		ret = ret ?: check_idle(chip);
		if (ret)
			pr_err("komodo-meter: failed to restore meter %d: %d\n",
			       chip + 14, ret);
	}
	mutex_unlock(&meter_lock);
	root_device_unregister(dev);
	if (awake)
		unregister_pm_notifier(&prevent);
}

static int __init komodo_meter_init(void)
{
	struct device_node *np;
	int ret, i;

	if (!of_machine_is_compatible("google,zumapro-komodo"))
		return -ENODEV;
	if (awake && external)
		return -EINVAL;
	layout = external ? external_set : (awake ? awake_set : idle_set);
	if (awake) {
		ret = register_pm_notifier(&prevent);
		if (ret)
			return ret;
	}
	dev = root_device_register("komodo-meter");
	if (IS_ERR(dev)) {
		if (awake)
			unregister_pm_notifier(&prevent);
		return PTR_ERR(dev);
	}
	np = of_find_compatible_node(NULL, NULL, "google,zumapro-acpm-ipc");
	if (!np) {
		ret = -ENODEV;
		goto fail;
	}
	acpm = devm_acpm_get_by_node(dev, np);
	of_node_put(np);
	if (IS_ERR(acpm)) {
		ret = PTR_ERR(acpm);
		goto fail;
	}
	for (i = 0; i < 2; i++) {
		ret = check_idle(i);
		if (ret)
			goto fail;
	}
	for (i = 0; i < 2; i++) {
		changed++;
		ret = set_meter(i, true);
		if (ret)
			goto fail;
	}
	msleep(100);
	for (i = 0; i < 2; i++) {
		ret = capture(i, NULL);
		if (ret)
			goto fail;
	}
	mutex_lock(&meter_lock);
	ready = true;
	mutex_unlock(&meter_lock);
	return 0;
fail:
	meter_release();
	return ret;
}
module_init(komodo_meter_init);
module_exit(meter_release);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo S2MPG14/15 rail power accumulator");
