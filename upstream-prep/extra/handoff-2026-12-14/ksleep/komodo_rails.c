// SPDX-License-Identifier: GPL-2.0-only
/*
 * Single read-only Komodo PMIC snapshot, no IRQ/status or trim reads.
 * Address ranges from Samsung's s2mpg14/15-register.h, channel numbering
 * and the eight-byte limit from drivers/mfd/sec-acpm.c.
 */
#include <linux/device.h>
#include <linux/firmware/samsung/exynos-acpm-protocol.h>
#include <linux/module.h>
#include <linux/of.h>

static char snapshot[640];
module_param_string(snapshot, snapshot, sizeof(snapshot), 0400);
MODULE_PARM_DESC(snapshot, "PMIC rail controls, PCTRLSEL and meter configuration");

static const struct rail_range {
	u8 chan, type, start, last;
} ranges[] = {
	{ 0, 0x01, 0x17, 0x45 },
	{ 0, 0x01, 0x97, 0xa1 },
	{ 1, 0x01, 0x0e, 0x4d },
	{ 1, 0x01, 0xa6, 0xaf },
	{ 0, 0x0a, 0x08, 0x09 },
	{ 0, 0x0a, 0x0b, 0x1c },
	{ 1, 0x0a, 0x08, 0x1c },
};

static int read_rails(struct acpm_handle *acpm)
{
	size_t pos = 0;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(ranges); i++) {
		const struct rail_range *r = &ranges[i];
		u8 buf[8], addr = r->start;

		pos += scnprintf(snapshot + pos, sizeof(snapshot) - pos,
				 "%u %02x %02x ", r->chan, r->type, addr);
		while (addr <= r->last) {
			u8 n = min_t(u8, sizeof(buf), r->last + 1 - addr);
			int ret;

			ret = acpm->ops->pmic.bulk_read(acpm, 2, r->type, addr,
							r->chan, n, buf);
			if (ret)
				return ret;
			pos += scnprintf(snapshot + pos, sizeof(snapshot) - pos,
					 "%*phN", n, buf);
			addr += n;
		}
		if (pos + 2 >= sizeof(snapshot))
			return -EOVERFLOW;
		snapshot[pos++] = '\n';
		snapshot[pos] = 0;
	}
	return 0;
}

static int __init komodo_rails_init(void)
{
	struct acpm_handle *acpm;
	struct device_node *np;
	struct device *dev;
	int ret;

	if (!of_machine_is_compatible("google,zumapro-komodo"))
		return -ENODEV;

	dev = root_device_register("komodo-rails");
	if (IS_ERR(dev))
		return PTR_ERR(dev);
	np = of_find_compatible_node(NULL, NULL, "google,zumapro-acpm-ipc");
	if (!np) {
		ret = -ENODEV;
		goto out;
	}
	acpm = devm_acpm_get_by_node(dev, np);
	of_node_put(np);
	ret = IS_ERR(acpm) ? PTR_ERR(acpm) : read_rails(acpm);
out:
	root_device_unregister(dev);
	return ret;
}
module_init(komodo_rails_init);

static void __exit komodo_rails_exit(void)
{
}
module_exit(komodo_rails_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo read-only regulator snapshot");
