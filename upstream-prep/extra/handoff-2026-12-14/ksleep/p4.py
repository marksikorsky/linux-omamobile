import re
def patch(path, edits):
    s = open(path).read()
    for a, b, cnt in edits:
        assert s.count(a) == cnt, (path, a[:60], s.count(a))
        s = s.replace(a, b)
    open(path, 'w').write(s)

patch('drivers/phy/samsung/phy-samsung-ufs.h', [(
'''	int ufs_phy_state;
	enum phy_mode mode;
};''',
'''	int ufs_phy_state;
	enum phy_mode mode;
	bool slept;
};''', 1)])

patch('drivers/phy/samsung/phy-samsung-ufs.c', [(
'''	if (ss_phy->ufs_phy_state == CFG_PRE_INIT) {
		ret = samsung_ufs_phy_calibrate(phy);
		if (ret) {
			dev_err(ss_phy->dev, "ufs phy calibration failed\\n");
			goto disable_clks;
		}
	}

	return 0;
''',
'''	if (ss_phy->ufs_phy_state == CFG_PRE_INIT) {
		ret = samsung_ufs_phy_calibrate(phy);
		if (ret && ss_phy->slept) {
			/*
			 * A system sleep may have taken the power of the whole
			 * block: the host is in its reset then, and the PHY
			 * doesn't lock. The host powers the PHY off and on
			 * again when it starts the link, so leave it out of
			 * isolation with its clocks running, as the host's
			 * reset finds it after a cold start, and to be
			 * calibrated from the beginning then.
			 */
			dev_info(ss_phy->dev,
				 "no calibration after the sleep, left for the link start-up\\n");
			ss_phy->ufs_phy_state = CFG_PRE_INIT;
			ret = 0;
		}
		if (ret) {
			dev_err(ss_phy->dev, "ufs phy calibration failed\\n");
			goto disable_clks;
		}
	}

	ss_phy->slept = false;

	return 0;
''', 1), (
'''	phy_set_drvdata(gen_phy, phy);
''',
'''	phy_set_drvdata(gen_phy, phy);
	platform_set_drvdata(pdev, phy);
''', 1), (
'''static struct platform_driver samsung_ufs_phy_driver = {
	.probe  = samsung_ufs_phy_probe,
	.driver = {
		.name = "samsung-ufs-phy",
''',
'''static int samsung_ufs_phy_resume_noirq(struct device *dev)
{
	struct samsung_ufs_phy *ss_phy = dev_get_drvdata(dev);

	ss_phy->slept = true;

	return 0;
}

static DEFINE_NOIRQ_DEV_PM_OPS(samsung_ufs_phy_pm_ops, NULL,
			       samsung_ufs_phy_resume_noirq);

static struct platform_driver samsung_ufs_phy_driver = {
	.probe  = samsung_ufs_phy_probe,
	.driver = {
		.name = "samsung-ufs-phy",
		.pm = pm_sleep_ptr(&samsung_ufs_phy_pm_ops),
''', 1)])

patch('drivers/ufs/host/ufs-exynos.h', [(
'''	int (*suspend)(struct exynos_ufs *ufs);
''',
'''	int (*suspend)(struct exynos_ufs *ufs);
	int (*resume)(struct exynos_ufs *ufs);
''', 1)])

patch('drivers/ufs/host/ufs-exynos.c', [(
'''static int exynos_ufs_resume(struct ufs_hba *hba, enum ufs_pm_op pm_op)
{
	struct exynos_ufs *ufs = ufshcd_get_variant(hba);

''',
'''static int exynos_ufs_resume(struct ufs_hba *hba, enum ufs_pm_op pm_op)
{
	struct exynos_ufs *ufs = ufshcd_get_variant(hba);

	if (ufs->drv_data->resume)
		ufs->drv_data->resume(ufs);

''', 1), (
'''static int gs101_ufs_suspend(struct exynos_ufs *ufs)
{
	hci_writel(ufs, 0 << 0, HCI_GPIO_OUT);
	return 0;
}
''',
'''static int gs101_ufs_suspend(struct exynos_ufs *ufs)
{
	hci_writel(ufs, 0 << 0, HCI_GPIO_OUT);
	return 0;
}

/*
 * A system sleep may take the power of the whole block, and with it what
 * the driver set once at its start: the clock gating control, and the
 * coherency of the host's memory accesses, without which it reads stale
 * data past the CPU caches.
 */
static int gs101_ufs_resume(struct exynos_ufs *ufs)
{
	u32 reg;

	reg = hci_readl(ufs, HCI_IOP_ACG_DISABLE);
	hci_writel(ufs, reg & ~HCI_IOP_ACG_DISABLE_EN, HCI_IOP_ACG_DISABLE);

	return exynos_ufs_shareability(ufs);
}
''', 1), (
'''	.suspend		= gs101_ufs_suspend,
''',
'''	.suspend		= gs101_ufs_suspend,
	.resume			= gs101_ufs_resume,
''', 4)])
