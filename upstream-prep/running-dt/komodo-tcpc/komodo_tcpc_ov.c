// SPDX-License-Identifier: GPL-2.0-only
/* Trial only: apply the Komodo TCPC overlay to the live tree. Unload removes it. */
#include <linux/module.h>
#include <linux/of.h>

extern const char komodo_tcpc_dtbo[], komodo_tcpc_dtbo_end[];
asm(".section .rodata\n.balign 8\n.global komodo_tcpc_dtbo\nkomodo_tcpc_dtbo:\n"
    ".incbin \"" DTBO_PATH "\"\n.global komodo_tcpc_dtbo_end\nkomodo_tcpc_dtbo_end:\n.previous\n");

static int ovcs = -1;
static struct property phandle_prop = { .name = "phandle", .length = 4 };
static struct property supplies_prop = { .name = "power-supplies", .length = 4 };
static __be32 ph_be;

#define TCPC "/soc/usi@108d00c0/i2c@108d0000/tcpc@25"
#define CHG "/soc/usi@108d00c0/i2c@108d0000/charger@69"

/* The charger's power-supplies needs a phandle on the TCPC node. */
static int link_charger(void)
{
	struct device_node *np, *t = of_find_node_by_path(TCPC), *c = of_find_node_by_path(CHG);
	phandle ph = 0x7ffffff0;
	int ret = -ENODEV;

	if (!t || !c)
		goto out;
	if (!t->phandle) {
		while ((np = of_find_node_by_phandle(ph))) {
			of_node_put(np);
			ph++;
		}
		t->phandle = ph;
		ph_be = cpu_to_be32(t->phandle);
		phandle_prop.value = &ph_be;
		of_add_property(t, &phandle_prop);
	}
	ph_be = cpu_to_be32(t->phandle);
	supplies_prop.value = &ph_be;
	ret = of_find_property(c, "power-supplies", NULL) ? 0 : of_add_property(c, &supplies_prop);
	pr_info("komodo_tcpc_ov: tcpc phandle %#x, charger link %d\n", t->phandle, ret);
out:
	of_node_put(t);
	of_node_put(c);
	return ret;
}

static int __init ov_init(void)
{
	int ret = of_overlay_fdt_apply(komodo_tcpc_dtbo, komodo_tcpc_dtbo_end - komodo_tcpc_dtbo, &ovcs, NULL);
	pr_info("komodo_tcpc_ov: apply %d (id %d)\n", ret, ovcs);
	if (ret == -EBUSY || ret == 0)
		link_charger();
	return ret;
}

static void __exit ov_exit(void)
{
	if (ovcs >= 0)
		pr_info("komodo_tcpc_ov: remove %d\n", of_overlay_remove(&ovcs));
}

module_init(ov_init);
module_exit(ov_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo trial: MAX77779 TCPC overlay");
