// SPDX-License-Identifier: GPL-2.0-only
/* Trial only: apply the Komodo TCPC overlay to the live tree. Unload removes it. */
#include <linux/module.h>
#include <linux/of.h>

extern const char komodo_pd_dtbo[], komodo_pd_dtbo_end[];
asm(".section .rodata\n.balign 8\n.global komodo_pd_dtbo\nkomodo_pd_dtbo:\n"
    ".incbin \"" DTBO_PATH "\"\n.global komodo_pd_dtbo_end\nkomodo_pd_dtbo_end:\n.previous\n");

static int ovcs = -1;
static int __init ov_init(void)
{
	int ret = of_overlay_fdt_apply(komodo_pd_dtbo, komodo_pd_dtbo_end - komodo_pd_dtbo, &ovcs, NULL);
	pr_info("komodo_pd_ov: apply %d (id %d)\n", ret, ovcs);
	return ret;
}

static void __exit ov_exit(void)
{
	if (ovcs >= 0)
		pr_info("komodo_pd_ov: remove %d\n", of_overlay_remove(&ovcs));
}

module_init(ov_init);
module_exit(ov_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Komodo trial: sink PDOs overlay");

