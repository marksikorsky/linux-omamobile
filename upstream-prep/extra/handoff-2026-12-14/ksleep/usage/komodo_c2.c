// SPDX-License-Identifier: GPL-2.0
/* Local experiment for kernel #8. No PSCI or PMU calls here. Leave the
 * boot-local overlay in place: psci-cpuidle has no remove callback.
 * Bind the existing platform driver from userspace only after init.
 */
#include <linux/cpu.h>
#include <linux/cpuidle.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/pm_qos.h>
#include <linux/suspend.h>
#include <linux/workqueue.h>
#include "overlay.h"

static struct pm_qos_request latency;
static bool ready, sealed;
static unsigned int window;
static int overlay;

static int guard_suspend(struct notifier_block *nb, unsigned long event, void *unused)
{
	switch (event) {
	case PM_SUSPEND_PREPARE:
	case PM_HIBERNATION_PREPARE:
	case PM_RESTORE_PREPARE:
		return NOTIFY_BAD;
	default:
		return NOTIFY_DONE;
	}
}
static struct notifier_block guard = { .notifier_call = guard_suspend };

static void expire(struct work_struct *work)
{
	cpu_latency_qos_update_request(&latency, 0);
	WRITE_ONCE(window, 0);
}
static DECLARE_DELAYED_WORK(deadline, expire);

/* Calls from sysfs serialize via the kernel parameter lock. The systemd
 * harness disables state1 on all eight CPUs before permanently sealing.
 */
static int set_window(const char *val, const struct kernel_param *kp)
{
	int n;

	if (!ready || sealed || kstrtoint(val, 10, &n) || n < -1 || n > 135)
		return -EINVAL;
	cancel_delayed_work_sync(&deadline);
	expire(NULL);
	if (n == -1) {
		sealed = true;
		unregister_pm_notifier(&guard);
		cpu_latency_qos_remove_request(&latency);
	} else if (n) {
		if (num_online_cpus() != 8)
			return -EBUSY;
		WRITE_ONCE(window, n);
		cpu_latency_qos_update_request(&latency, PM_QOS_DEFAULT_VALUE);
		schedule_delayed_work(&deadline, msecs_to_jiffies(1000 * n));
	}
	return 0;
}

static int get_window(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%d\n", sealed ? -1 : (int)READ_ONCE(window));
}

static const struct kernel_param_ops ops = { .set = set_window, .get = get_window };
module_param_cb(seconds, &ops, NULL, 0600);

static int __init komodo_init(void)
{
	int ret, i;
	struct device_node *np;

	if (!of_machine_is_compatible("google,zumapro-komodo") ||
	    num_present_cpus() != 8 || num_online_cpus() != 8)
		return -ENODEV;
	np = of_find_node_by_path("/cpus/idle-states");
	if (np) {
		of_node_put(np);
		return -EEXIST;
	}
	for (i = 0; i < 8; ++i) {
		np = of_get_cpu_node(i, NULL);
		if (!np)
			return -ENODEV;
		ret = of_property_present(np, "cpu-idle-states") ||
		      of_property_present(np, "power-domains") ||
		      !of_device_is_compatible(np, i < 4 ? "arm,cortex-a520" :
					       i < 7 ? "arm,cortex-a720" : "arm,cortex-x4");
		of_node_put(np);
		if (ret)
			return -EINVAL;
	}
	ret = register_pm_notifier(&guard);
	if (ret)
		return ret;
	cpu_latency_qos_add_request(&latency, 0);
	ret = of_overlay_fdt_apply(komodo_dtbo, sizeof(komodo_dtbo), &overlay, NULL);
	if (ret) {
		if (overlay)
			of_overlay_remove(&overlay);
		cpu_latency_qos_remove_request(&latency);
		unregister_pm_notifier(&guard);
		return ret;
	}
	ready = true;
	return 0;
}
module_init(komodo_init);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo per-core PSCI trial with timed CPU latency guard");
