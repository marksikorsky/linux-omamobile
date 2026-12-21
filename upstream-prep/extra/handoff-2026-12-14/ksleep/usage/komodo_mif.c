// SPDX-License-Identifier: GPL-2.0
/* One short MIF reduction at a time. Raise it on the first runtime resume
 * request from the GPU or either camera. Never sleep in the trace callback.
 * The passive touchscreen listener never reads or changes a report.
 */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/cpufreq.h>
#include <linux/i2c.h>
#include <linux/input.h>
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
#define LIGHT  1014000000UL
#define GPU_MIN 150000000UL

static struct clk *mif, *core;
static struct device *gpu, *wide, *tele;
static DEFINE_MUTEX(policy);
/* 0 disarmed, 1 armed, other values are a boost request timestamp. */
static atomic64_t armed = ATOMIC64_INIT(0);
static bool ready;
static bool moving;
static atomic64_t last_input;
static unsigned int light_enters;
static unsigned long light_us;
module_param(light_enters, uint, 0444);
module_param(light_us, ulong, 0444);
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
	unsigned long rate = moving ? LIGHT : STILL;

	lockdep_assert_held(&policy);
	request_ns = atomic64_xchg(&armed, 0);
	if (!request_ns)
		return 0;
	/* DPMS-off or another owner may already have changed the rate. */
	if (clk_get_rate(mif) == rate) {
		ret = set_rate(NORMAL);
		if (ret && clk_get_rate(mif) == rate)
			ret = set_rate(NORMAL);
	}
	t = ktime_get_ns();
	if (moving)
		light_us += div_u64(t - started, 1000);
	else
		low_us += div_u64(t - started, 1000);
	WRITE_ONCE(moving, false);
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

static void request_boost(void)
{
	if (atomic64_read(&armed) == 1 &&
	    atomic64_cmpxchg(&armed, 1, ktime_get_ns()) == 1)
		queue_work(system_highpri_wq, &raise_work);
}

static void on_resume(void *ignore, struct device *dev, int flags)
{
	if (dev == tele || dev == wide ||
	    (dev == gpu && (!READ_ONCE(moving) || !pm_runtime_active(gpu))))
		request_boost();
}

/* First input after a pause. Keep scheduler and thermal ceilings in charge.
 * All constraints belong to this module, not to the sysfs user.
 */
static struct {
	unsigned int cpu, khz;
	struct cpufreq_policy *policy;
	struct freq_qos_request request;
} floors[] = {
	{ .cpu = 4, .khz = 1795000 },
	{ .cpu = 0, .khz = 1548000 },
	{ .cpu = 7, .khz = 1885000 },
};
static unsigned int bursts;
module_param(bursts, uint, 0444);

static void end_burst(struct work_struct *work)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(floors); i++)
		freq_qos_update_request(&floors[i].request, FREQ_QOS_MIN_DEFAULT_VALUE);
}
static DECLARE_DELAYED_WORK(release_work, end_burst);

static void begin_burst(struct work_struct *work)
{
	int i;

	cancel_delayed_work_sync(&release_work);
	if (pm_suspend_target_state != PM_SUSPEND_ON) {
		end_burst(NULL);
		return;
	}
	for (i = 0; i < ARRAY_SIZE(floors); i++)
		freq_qos_update_request(&floors[i].request, floors[i].khz);
	bursts++;
	queue_delayed_work(system_highpri_wq, &release_work, msecs_to_jiffies(80));
}
static DECLARE_WORK(burst_work, begin_burst);

static void free_floors(void)
{
	int i;

	cancel_work_sync(&burst_work);
	cancel_delayed_work_sync(&release_work);
	for (i = 0; i < ARRAY_SIZE(floors); i++) {
		if (freq_qos_request_active(&floors[i].request))
			freq_qos_remove_request(&floors[i].request);
		if (floors[i].policy)
			cpufreq_cpu_put(floors[i].policy);
	}
}

static int add_floors(void)
{
	int ret, i;

	for (i = 0; i < ARRAY_SIZE(floors); i++) {
		floors[i].policy = cpufreq_cpu_get(floors[i].cpu);
		if (!floors[i].policy)
			return -ENODEV;
		ret = freq_qos_add_request(&floors[i].policy->constraints,
					   &floors[i].request, FREQ_QOS_MIN,
					   FREQ_QOS_MIN_DEFAULT_VALUE);
		if (ret < 0)
			return ret;
	}
	return 0;
}

static void first_input(void)
{
	if (atomic64_read(&armed) == 1) {
		queue_work(system_highpri_wq, &burst_work);
		request_boost();
	}
}

/* The GPU governor has seen enough work for a higher OPP. Do not
 * acquire a clock or policy lock while the clock framework calls us.
 */
static int gpu_change(struct notifier_block *nb, unsigned long event, void *data)
{
	struct clk_notifier_data *n = data;

	if (event == PRE_RATE_CHANGE && n->new_rate > GPU_MIN)
		request_boost();
	return NOTIFY_DONE;
}

static struct notifier_block gpu_nb = { .notifier_call = gpu_change };

/* Called once per batch. Do not inspect, store or filter the contents. */
static unsigned int on_activity(struct input_handle *handle,
				struct input_value *unused, unsigned int count)
{
	u64 now = ktime_get_ns();
	u64 prev = atomic64_xchg(&last_input, now);

	if (!READ_ONCE(moving) || now - prev > 200 * NSEC_PER_MSEC)
		first_input();
	return count;
}

static bool listening;
module_param(listening, bool, 0444);

static bool match_touch(struct input_handler *handler, struct input_dev *dev)
{
	return dev->name && dev->phys &&
	       !strcmp(dev->name, "Synaptics TouchComm Touchscreen") &&
	       !strcmp(dev->phys, "input/ts");
}

static int connect_touch(struct input_handler *handler, struct input_dev *dev,
			 const struct input_device_id *id)
{
	struct input_handle *handle;
	int ret;

	if (listening)
		return -EBUSY;
	handle = kzalloc_obj(*handle);
	if (!handle)
		return -ENOMEM;
	handle->dev = dev;
	handle->handler = handler;
	handle->name = handler->name;
	ret = input_register_handle(handle);
	if (ret)
		goto fail;
	ret = input_open_device(handle);
	if (ret) {
		input_unregister_handle(handle);
		goto fail;
	}
	WRITE_ONCE(listening, true);
	return 0;
fail:
	kfree(handle);
	return ret;
}

static void disconnect_touch(struct input_handle *handle)
{
	WRITE_ONCE(listening, false);
	request_boost();
	input_close_device(handle);
	input_unregister_handle(handle);
	kfree(handle);
}

static const struct input_device_id touch_ids[] = {
	{ .flags = INPUT_DEVICE_ID_MATCH_EVBIT, .evbit = { BIT_MASK(EV_ABS) } },
	{ }
};

static struct input_handler touch_handler = {
	.name = "komodo-mif",
	.id_table = touch_ids,
	.passive_observer = true,
	.match = match_touch,
	.connect = connect_touch,
	.disconnect = disconnect_touch,
	.events = on_activity,
};

/* Test the same wake path from an offscreen fixture without generating
 * a touchscreen event or interacting with the session.
 */
static int pulse(const char *value, const struct kernel_param *kp)
{
	if (!ready || !sysfs_streq(value, "1"))
		return -EINVAL;
	first_input();
	return 0;
}
static const struct kernel_param_ops pulse_ops = { .set = pulse };
module_param_cb(pulse, &pulse_ops, NULL, 0200);

static bool quiet(struct device *dev)
{
	return pm_runtime_suspended(dev) && !atomic_read(&dev->power.usage_count);
}

static int lease_start(const char *value, bool active)
{
	int ret;
	unsigned int n;
	unsigned long rate = active ? LIGHT : STILL;

	if (!ready || kstrtouint(value, 10, &n) || n > 4)
		return -EINVAL;
	if (!n) {
		cancel_delayed_work_sync(&timeout_work);
		guard(mutex)(&policy);
		return restore_locked();
	}

	guard(mutex)(&policy);
	if (errors || !READ_ONCE(listening) || pm_suspend_target_state != PM_SUSPEND_ON)
		return -EIO;
	if (atomic64_read(&armed) > 1)
		return -EAGAIN;
	if (atomic64_read(&armed) && moving != active)
		return -EBUSY;
	if (!atomic64_read(&armed)) {
		if (clk_get_rate(mif) != NORMAL)
			return -EBUSY;
		started = ktime_get_ns();
		WRITE_ONCE(moving, active);
		atomic64_set(&armed, 1);
		smp_mb();
		if ((active ? (!pm_runtime_active(gpu) || clk_get_rate(core) != GPU_MIN)
			    : !quiet(gpu)) || !quiet(wide) || !quiet(tele)) {
			atomic64_set(&armed, 0);
			WRITE_ONCE(moving, false);
			return -EAGAIN;
		}
		ret = set_rate(rate);
		if (ret) {
			restore_locked();
			return ret;
		}
		if (active)
			light_enters++;
		else
			enters++;
	} else if (clk_get_rate(mif) != rate) {
		restore_locked();
		return -EBUSY;
	}
	mod_delayed_work(system_highpri_wq, &timeout_work, n * HZ);
	return 0;
}

static int set_seconds(const char *value, const struct kernel_param *kp)
{
	return lease_start(value, false);
}

static int set_light(const char *value, const struct kernel_param *kp)
{
	return lease_start(value, true);
}

static const struct kernel_param_ops light_ops = { .set = set_light };
module_param_cb(light, &light_ops, NULL, 0200);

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
	free_floors();
	clk_put(core);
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
	core = clk_get(gpu, "core");
	if (IS_ERR(core)) {
		ret = PTR_ERR(core);
		core = NULL;
		goto fail;
	}
	if (strcmp(__clk_get_name(core), "gpu"))
		goto fail;
	ret = add_floors();
	if (ret)
		goto fail;
	ret = register_pm_notifier(&pm_nb);
	if (ret)
		goto fail;
	ret = input_register_handler(&touch_handler);
	if (ret) {
		unregister_pm_notifier(&pm_nb);
		goto fail;
	}
	ret = clk_notifier_register(core, &gpu_nb);
	if (ret) {
		input_unregister_handler(&touch_handler);
		unregister_pm_notifier(&pm_nb);
		goto fail;
	}
	ret = listening ? register_trace_rpm_resume(on_resume, NULL) : -ENODEV;
	if (ret) {
		clk_notifier_unregister(core, &gpu_nb);
		input_unregister_handler(&touch_handler);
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
	input_unregister_handler(&touch_handler);
	clk_notifier_unregister(core, &gpu_nb);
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
