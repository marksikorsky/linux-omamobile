// SPDX-License-Identifier: GPL-2.0
/* One short MIF reduction at a time. Raise it on the first runtime resume
 * request from the GPU or either camera. Never sleep in the trace callback.
 * No input, pixel data, register access, private symbols or polling here.
 */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/i2c.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/suspend.h>
#include <linux/tracepoint.h>
#include <linux/workqueue.h>
#include <trace/events/rpm.h>
#include <dt-bindings/clock/google,zumapro-acpm.h>

#define NORMAL 2028000000UL
#define STILL   546000000UL

static struct clk *mif;
static struct device *gpu, *wide, *tele;
static DEFINE_MUTEX(policy);
/* 0 disarmed, 1 armed, other values are a boost request timestamp. */
static atomic64_t armed = ATOMIC64_INIT(0);
static bool ready;
static int errors;
static u64 started;
static unsigned long low_us;
static unsigned int last_us, max_us, resumes, enters;
module_param(errors, int, 0444);
module_param(low_us, ulong, 0444);
module_param(last_us, uint, 0444);
module_param(max_us, uint, 0444);
module_param(resumes, uint, 0444);
module_param(enters, uint, 0444);

static int set_rate(unsigned long hz)
{
	int ret = clk_set_rate(mif, hz);

	if (!ret && clk_get_rate(mif) != hz)
		ret = -EIO;
	if (ret)
		errors++;
	return ret;
}

static int restore_locked(void)
{
	int ret = 0;
	u64 t, request_ns;

	lockdep_assert_held(&policy);
	request_ns = atomic64_xchg(&armed, 0);
	if (!request_ns)
		return 0;
	/* DPMS-off or another owner may already have changed the rate. */
	if (clk_get_rate(mif) == STILL) {
		ret = set_rate(NORMAL);
		if (ret && clk_get_rate(mif) == STILL)
			ret = set_rate(NORMAL);
	}
	t = ktime_get_ns();
	low_us += div_u64(t - started, 1000);
	if (request_ns > 1) {
		last_us = div_u64(t - request_ns, 1000);
		max_us = max(max_us, last_us);
		resumes++;
	}
	return ret;
}

static void boost(struct work_struct *work);
static DECLARE_WORK(raise_work, boost);
static DECLARE_DELAYED_WORK(timeout_work, boost);

static void boost(struct work_struct *work)
{
	guard(mutex)(&policy);
	if (work != &raise_work || atomic64_read(&armed) > 1)
		restore_locked();
}

static void on_resume(void *ignore, struct device *dev, int flags)
{
	if (dev != gpu && dev != tele && dev != wide)
		return;
	if (atomic64_read(&armed) == 1 &&
	    atomic64_cmpxchg(&armed, 1, ktime_get_ns()) == 1)
		queue_work(system_highpri_wq, &raise_work);
}

static bool quiet(struct device *dev)
{
	return pm_runtime_suspended(dev) && !atomic_read(&dev->power.usage_count);
}

static int set_seconds(const char *value, const struct kernel_param *kp)
{
	int ret;
	unsigned int n;

	if (!ready || kstrtouint(value, 10, &n) || n > 4)
		return -EINVAL;
	if (!n) {
		cancel_delayed_work_sync(&timeout_work);
		guard(mutex)(&policy);
		return restore_locked();
	}

	guard(mutex)(&policy);
	if (errors || pm_suspend_target_state != PM_SUSPEND_ON)
		return -EIO;
	if (atomic64_read(&armed) > 1)
		return -EAGAIN;
	if (!atomic64_read(&armed)) {
		if (clk_get_rate(mif) != NORMAL)
			return -EBUSY;
		started = ktime_get_ns();
		atomic64_set(&armed, 1);
		smp_mb();
		if (!quiet(gpu) || !quiet(wide) || !quiet(tele)) {
			atomic64_set(&armed, 0);
			return -EAGAIN;
		}
		ret = set_rate(STILL);
		if (ret) {
			restore_locked();
			return ret;
		}
		enters++;
	} else if (clk_get_rate(mif) != STILL) {
		restore_locked();
		return -EBUSY;
	}
	mod_delayed_work(system_highpri_wq, &timeout_work, n * HZ);
	return 0;
}

static int get_seconds(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%d\n", (int)min_t(s64, atomic64_read(&armed), 2));
}

static const struct kernel_param_ops ops = {
	.set = set_seconds,
	.get = get_seconds,
};
module_param_cb(lease, &ops, NULL, 0600);

static int pm_prepare(struct notifier_block *nb, unsigned long action, void *unused)
{
	if (action == PM_SUSPEND_PREPARE || action == PM_HIBERNATION_PREPARE) {
		guard(mutex)(&policy);
		if (restore_locked())
			return NOTIFY_BAD;
	}
	return NOTIFY_DONE;
}

static struct notifier_block pm_nb = { .notifier_call = pm_prepare };

static void drop_refs(void)
{
	put_device(wide);
	put_device(tele);
	put_device(gpu);
	clk_put(mif);
}

static int __init policy_init(void)
{
	struct of_phandle_args spec = {
		.args_count = 1,
		.args = { ZUMAPRO_CLK_ACPM_DVFS_MIF },
	};
	int ret;

	if (!of_machine_is_compatible("google,zumapro-komodo"))
		return -ENODEV;
	spec.np = of_find_compatible_node(NULL, NULL, "google,zumapro-acpm-ipc");
	if (!spec.np)
		return -ENODEV;
	mif = of_clk_get_from_provider(&spec);
	of_node_put(spec.np);
	if (IS_ERR(mif))
		return PTR_ERR(mif);
	gpu = bus_find_device_by_name(&platform_bus_type, NULL, "1f000000.gpu");
	wide = bus_find_device_by_name(&i2c_bus_type, NULL, "3-003d");
	tele = bus_find_device_by_name(&i2c_bus_type, NULL, "0-001a");
	ret = -ENODEV;
	if (!gpu || !wide || !tele || strcmp(__clk_get_name(mif), "mif") ||
	    !pm_runtime_enabled(gpu) || !pm_runtime_enabled(wide) || !pm_runtime_enabled(tele))
		goto fail;
	ret = register_pm_notifier(&pm_nb);
	if (ret)
		goto fail;
	ret = register_trace_rpm_resume(on_resume, NULL);
	if (ret) {
		unregister_pm_notifier(&pm_nb);
		goto fail;
	}
	ready = true;
	return 0;
fail:
	drop_refs();
	return ret;
}

static void __exit policy_exit(void)
{
	ready = false;
	unregister_trace_rpm_resume(on_resume, NULL);
	tracepoint_synchronize_unregister();
	unregister_pm_notifier(&pm_nb);
	cancel_delayed_work_sync(&timeout_work);
	cancel_work_sync(&raise_work);
	mutex_lock(&policy);
	restore_locked();
	mutex_unlock(&policy);
	drop_refs();
}

module_init(policy_init);
module_exit(policy_exit);
MODULE_DESCRIPTION("Short Komodo MIF lease with runtime PM boost");
MODULE_LICENSE("GPL");
