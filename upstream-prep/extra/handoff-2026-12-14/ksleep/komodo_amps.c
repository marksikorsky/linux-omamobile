// SPDX-License-Identifier: GPL-2.0-only
/*
 * Komodo bring-up on kernel #8. Both CS35L41s lose their state over MIF
 * sleep. The ASoC driver expects retention with cirrus,dsp-no-hibernate.
 * Use its cached setup, exactly as in cs35l41_runtime_resume(). No DSP
 * firmware, volume, boost or protection parameters are set here.
 */
#include <linux/module.h>
#include <linux/of.h>
#include <linux/pm_runtime.h>
#include <linux/regmap.h>
#include <linux/spi/spi.h>
#include <linux/suspend.h>
#include <sound/cs35l41.h>

static bool recover;
module_param(recover, bool, 0400);
MODULE_PARM_DESC(recover, "Check idle amps for lost state on module insertion");

struct km_amp {
	struct device *dev;
	struct regmap *map;
	int irq;
};

static struct km_amp amps[2];

static int km_sync(struct km_amp *amp)
{
	struct regmap *map = amp->map;
	struct device *dev = amp->dev;
	unsigned int before, hw, power, id;
	int ret, lock_ret;

	ret = regmap_read_bypassed(map, CS35L41_DEVID, &id);
	if (ret || id != CS35L41_CHIP_ID)
		return ret ?: -ENODEV;
	ret = regmap_read(map, CS35L41_IRQ1_MASK1, &before);
	if (!ret)
		ret = regmap_read_bypassed(map, CS35L41_IRQ1_MASK1, &hw);
	if (ret || hw == before)
		return ret;
	if (before != CS35L41_INT1_MASK_DEFAULT || hw != U32_MAX)
		return -EINVAL;
	ret = regmap_read(map, CS35L41_PWR_CTRL1, &power);
	if (ret || (power & CS35L41_GLOBAL_EN_MASK))
		return ret ?: -EBUSY;
	ret = regmap_read_bypassed(map, CS35L41_PWR_CTRL1, &power);
	if (ret || (power & CS35L41_GLOBAL_EN_MASK))
		return ret ?: -EBUSY;

	regcache_mark_dirty(map);
	ret = cs35l41_test_key_unlock(dev, map);
	if (!ret)
		ret = regcache_sync(map);
	lock_ret = cs35l41_test_key_lock(dev, map);
	if (ret || lock_ret)
		return ret ?: lock_ret;
	ret = regmap_read_bypassed(map, CS35L41_IRQ1_MASK1, &hw);
	if (ret || hw != before)
		return ret ?: -EIO;
	dev_info(dev, "Komodo sleep: restored idle amplifier\n");
	return 0;
}

static int km_put_amps(bool restore)
{
	unsigned int i;
	int result = 0;

	for (i = 0; i < ARRAY_SIZE(amps); i++) {
		struct km_amp *a = &amps[i];
		int ret;

		if (!a->dev)
			continue;
		if (restore) {
			device_lock(a->dev);
			ret = a->dev->driver && dev_get_regmap(a->dev, NULL) == a->map ?
				km_sync(a) : -ENODEV;
			device_unlock(a->dev);
			if (ret) {
				dev_err(a->dev, "Komodo sleep: amp restore failed %d\n", ret);
				result = ret;
			}
		}
		enable_irq(a->irq);
		pm_runtime_mark_last_busy(a->dev);
		pm_runtime_put_autosuspend(a->dev);
		put_device(a->dev);
		a->dev = NULL;
	}
	return result;
}

static int km_get_amps(void)
{
	unsigned int i, power;
	int ret;

	for (i = 0; i < ARRAY_SIZE(amps); i++) {
		struct km_amp *a = &amps[i];
		struct device *dev;
		char name[16];

		snprintf(name, sizeof(name), "spi2.%u", i);
		dev = bus_find_device_by_name(&spi_bus_type, NULL, name);
		if (!dev) {
			ret = -ENODEV;
			goto fail;
		}
		a->irq = to_spi_device(dev)->irq;
		a->map = dev_get_regmap(dev, NULL);
		if (a->irq <= 0 || !a->map ||
		    !of_device_is_compatible(dev->of_node, "cirrus,cs35l41") ||
		    !of_property_read_bool(dev->of_node, "cirrus,dsp-no-hibernate")) {
			put_device(dev);
			ret = -ENODEV;
			goto fail;
		}
		ret = pm_runtime_resume_and_get(dev);
		if (ret < 0) {
			put_device(dev);
			goto fail;
		}
		disable_irq(a->irq);
		a->dev = dev;
		ret = regmap_read(a->map, CS35L41_PWR_CTRL1, &power);
		if (ret || (power & CS35L41_GLOBAL_EN_MASK)) {
			ret = ret ?: -EBUSY;
			goto fail;
		}
	}
	return 0;
fail:
	km_put_amps(false);
	return ret;
}

static int km_pm_event(struct notifier_block *nb, unsigned long event, void *unused)
{
	int ret = 0;

	if (event == PM_SUSPEND_PREPARE)
		ret = km_get_amps();
	else if (event == PM_POST_SUSPEND)
		ret = km_put_amps(true);
	return notifier_from_errno(ret);
}

static struct notifier_block km_nb = {
	.notifier_call = km_pm_event,
};

static int __init km_amps_init(void)
{
	int ret;

	if (!of_machine_is_compatible("google,zumapro-komodo"))
		return -ENODEV;
	if (recover) {
		ret = km_get_amps();
		if (ret)
			return ret;
		ret = km_put_amps(true);
		if (ret)
			return ret;
	}
	return register_pm_notifier(&km_nb);
}
module_init(km_amps_init);

static void __exit km_amps_exit(void)
{
	unregister_pm_notifier(&km_nb);
	km_put_amps(true);
}
module_exit(km_amps_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo idle amplifier resume for MIF sleep");
