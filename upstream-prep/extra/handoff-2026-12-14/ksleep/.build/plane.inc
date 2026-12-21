/*
 * Komodo uses a flip-only KMS driver. Keep DPUB (DECON, DSIM and PHY)
 * alive. DPUF0 has two ports on NOCL2AA and needs to go down. Save the
 * unscaled RGB plane used by gs-decon, while its trigger is masked.
 *
 * Offsets: Google's display/samsung cal_9865/regs-dpp.h and regs-decon.h.
 * Do not replay status, pending IRQs, reset or security registers.
 */
static bool keep_display;
module_param(keep_display, bool, 0644);
MODULE_PARM_DESC(keep_display, "Keep DPUB on and restore Komodo's RGB plane after a DPUF0 cycle");

#define KOMODO_DECON	0x19470000
#define KOMODO_DMA	0x19900000
#define KOMODO_DPP	0x19930000
#define KOMODO_SRAMC	0x19950000
#define KOMODO_HDR	0x19960000
#define DECON_TRIG_CON	0x30
#define DECON_MASKED	BIT(4)
#define RDMA_ENABLE	0x00
#define RDMA_BUSY	BIT(2)
#define RDMA_IN_CTRL	0x08
#define RDMA_SIZE	0x1c
#define RDMA_BASE	0x40

static struct {
	phys_addr_t base;
	u16 offset;
	u32 value;
} komodo_plane[] = {
	/* Read DMA, RGB, one plane. */
	{ KOMODO_DMA, RDMA_ENABLE }, { KOMODO_DMA, 0x130 }, { KOMODO_DMA, 0x134 },
	{ KOMODO_DMA, 0x140 }, { KOMODO_DMA, RDMA_IN_CTRL },
	{ KOMODO_DMA, 0x10 }, { KOMODO_DMA, 0x14 }, { KOMODO_DMA, 0x18 },
	{ KOMODO_DMA, RDMA_SIZE }, { KOMODO_DMA, 0x50 }, { KOMODO_DMA, 0x54 },
	{ KOMODO_DMA, 0x80 }, { KOMODO_DMA, 0x100 },
	/* SRAM destination and mode, DPP format, dimensions and 1:1 scaler. */
	{ KOMODO_SRAMC, 0x14 }, { KOMODO_SRAMC, 0x10 },
	{ KOMODO_DPP, 0x38 }, { KOMODO_DPP, 0x3c }, { KOMODO_DPP, 0x80 },
	{ KOMODO_DPP, 0x84 }, { KOMODO_DPP, 0x88 }, { KOMODO_DPP, 0x8c },
	{ KOMODO_DPP, 0x90 }, { KOMODO_DPP, 0x94 },
	{ KOMODO_HDR, 0x0c }, { KOMODO_HDR, 0x20 },
	{ KOMODO_DMA, RDMA_BASE },
};

static int komodo_plane_save(void)
{
	void __iomem *decon = zuma_map(KOMODO_DECON);
	void __iomem *dma = zuma_map(KOMODO_DMA);
	unsigned int i;

	if (!decon || !dma || !(readl(decon + DECON_TRIG_CON) & DECON_MASKED) ||
	    (readl(dma + RDMA_ENABLE) & RDMA_BUSY))
		return -EBUSY;
	if (readl(dma + RDMA_SIZE) != ((2992U << 16) | 1344) ||
	    ((readl(dma + RDMA_IN_CTRL) >> 8) & 0x3f) != 4 ||
	    !readl(dma + RDMA_BASE))
		return -EINVAL;

	for (i = 0; i < ARRAY_SIZE(komodo_plane); i++) {
		void __iomem *base = zuma_map(komodo_plane[i].base);

		komodo_plane[i].value = readl(base + komodo_plane[i].offset);
	}
	/* Only the outstanding transaction limit is writable here. */
	komodo_plane[0].value &= GENMASK(31, 24);
	return 0;
}

static void komodo_plane_restore(void)
{
	unsigned int i;

	if (!(zuma_stats.cycle_up & ZUMA_DPUF0) ||
	    !(zuma_stats.s2mpu_mask & BIT(6)) || !zuma_block_on(KOMODO_DECON) ||
	    !(readl(zuma_map(KOMODO_DECON) + DECON_TRIG_CON) & DECON_MASKED)) {
		pr_err("zuma-sleep: display not ready for plane restore\n");
		return;
	}
	for (i = 0; i < ARRAY_SIZE(komodo_plane); i++) {
		void __iomem *base = zuma_map(komodo_plane[i].base);

		writel(komodo_plane[i].value, base + komodo_plane[i].offset);
	}
	/* gs-decon requests a shadow update with its next normal flip. */
	zuma_stats.plane_restored = readl(zuma_map(KOMODO_DMA) + RDMA_SIZE) ==
				    ((2992U << 16) | 1344);
}

