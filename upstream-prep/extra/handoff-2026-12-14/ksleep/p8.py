p='/work/src/linux-komodo/drivers/ufs/host/ufs-exynos.c'
s=open(p).read()
def rep(a,b):
    global s
    assert s.count(a)==1,(a[:60],s.count(a)); s=s.replace(a,b)
assert 'exynos_ufs_dbg_ladder' not in s
rep('''static int exynos_ufs_hce_enable_notify(struct ufs_hba *hba,
					enum ufs_notify_change_status status)
{''','''/* BRING-UP ONLY: what each further failed start-up in a row tries. */
static unsigned int exynos_ufs_dbg_try;
static const struct {
	u32 low_us;
	u32 wait_ms;
	u32 hcs;
} exynos_ufs_dbg_ladder[] = {
	{ 5, 0, 0 }, { 5, 0, 0 }, { 5, 0, 0 },
	{ 5, 20, 0 }, { 5, 100, 0 }, { 5, 500, 0 },
	{ 5, 0, BIT(10) }, { 5, 100, BIT(10) },
	{ 2000, 100, 0 }, { 20000, 1000, BIT(10) },
	{ 5, 2000, 0 }, { 5, 0, 0 },
};

static void exynos_ufs_dbg_reset(struct ufs_hba *hba)
{
	struct exynos_ufs *ufs = ufshcd_get_variant(hba);
	unsigned int step = min_t(unsigned int, exynos_ufs_dbg_try,
				  ARRAY_SIZE(exynos_ufs_dbg_ladder) - 1);
	u32 low_us = exynos_ufs_dbg_ladder[step].low_us;
	u32 wait_ms = exynos_ufs_dbg_ladder[step].wait_ms;

	if (exynos_ufs_dbg_try)
		dev_info(hba->dev, "DBG try %u: reset low %u us, then wait %u ms, HCS |= %#x\\n",
			 exynos_ufs_dbg_try, low_us, wait_ms,
			 exynos_ufs_dbg_ladder[step].hcs);
	exynos_ufs_dbg_try++;

	hci_writel(ufs, 0 << 0, HCI_GPIO_OUT);
	if (low_us > 100)
		usleep_range(low_us, low_us + 100);
	else
		udelay(low_us);
	hci_writel(ufs, 1 << 0, HCI_GPIO_OUT);
	if (wait_ms)
		msleep(wait_ms);
}

static void exynos_ufs_dbg_hcs(struct exynos_ufs *ufs)
{
	unsigned int step = min_t(unsigned int,
				  exynos_ufs_dbg_try ? exynos_ufs_dbg_try - 1 : 0,
				  ARRAY_SIZE(exynos_ufs_dbg_ladder) - 1);
	u32 hcs = exynos_ufs_dbg_ladder[step].hcs;

	if (hcs)
		hci_writel(ufs, hci_readl(ufs, HCI_MISC) | hcs, HCI_MISC);
}

static int exynos_ufs_hce_enable_notify(struct ufs_hba *hba,
					enum ufs_notify_change_status status)
{''')
rep('''		ret = exynos_ufs_host_reset(hba);
		if (ret)
			return ret;
		exynos_ufs_dev_hw_reset(hba);
		break;
	case POST_CHANGE:
		exynos_ufs_calc_pwm_clk_div(ufs);''','''		ret = exynos_ufs_host_reset(hba);
		if (ret)
			return ret;
		exynos_ufs_dbg_reset(hba);
		break;
	case POST_CHANGE:
		exynos_ufs_dbg_hcs(ufs);
		exynos_ufs_calc_pwm_clk_div(ufs);''')
# success: report and start over
i=s.index('static int exynos_ufs_post_link(struct ufs_hba *hba)\n{')
j=s.index('\n\n',s.index('struct exynos_ufs *ufs = ufshcd_get_variant(hba);',i))
k=s.index(';\n\n',i)  # end of declarations block
# find end of the declaration block: first blank line after the opening brace
blank=s.index('\n\n',i)
s=s[:blank]+'''

	if (exynos_ufs_dbg_try > 1)
		dev_info(hba->dev, "DBG the link came up at try %u\\n",
			 exynos_ufs_dbg_try - 1);
	exynos_ufs_dbg_try = 0;'''+s[blank:]
open(p,'w').write(s)
